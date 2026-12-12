using System.Runtime.InteropServices;

namespace NaviApps.SoftwareLicensing.Polar;

/// <summary>Owns the foreign context until completion, independently of native handle disposal.</summary>
internal sealed class NativeOperation(IProviderNative native, Action<NativeOperation> onCompleted, CancellationToken token)
{
    private enum State { Pending, CancelRequested, DestroyRequested, Completed }

    private readonly object gate = new();
    private readonly TaskCompletionSource<PolarReply> source = new(TaskCreationOptions.RunContinuationsAsynchronously);
    private static readonly SoftwareLicensingPolarCompletion Completion = Complete;
    private static int contexts;
    private GCHandle context;
    private State state;
    private OperationHandle? operation;
    private CancellationTokenRegistration registration;
    internal Task<PolarReply> Task => source.Task;
    internal static int OutstandingContexts => Volatile.Read(ref contexts);

    internal void Start(IntPtr provider, byte[] intent)
    {
        var registered = token.UnsafeRegister(static value => ((NativeOperation)value!).Cancel(), this);
        bool abort;
        IntPtr pointer = IntPtr.Zero;
        lock (gate)
        {
            registration = registered;
            abort = state != State.Pending || token.IsCancellationRequested;
            if (!abort)
            {
                context = GCHandle.Alloc(this);
                Interlocked.Increment(ref contexts);
                pointer = GCHandle.ToIntPtr(context);
            }
        }
        if (abort) { Finish(null, NativeFailure.Cancelled(LicenseMutationOutcome.NotApplied)); return; }
        IntPtr started;
        try { started = native.Start(provider, intent, pointer, Completion); }
        catch (Exception error) { Finish(null, NativeFailure.Normalize(error)); return; }
        // NULL is a contract violation with no callback. Ordinary failures still return
        // a handle and complete exactly once through Completion.
        if (started == IntPtr.Zero) { Finish(null, new LicenseException(LicenseErrorCode.InvalidData)); return; }
        var installed = new OperationHandle(started, native);
        bool dispose;
        bool cancel;
        lock (gate)
        {
            dispose = state is State.Completed or State.DestroyRequested;
            cancel = state == State.CancelRequested;
            if (!dispose) operation = installed;
        }
        if (dispose) installed.Dispose();
        else if (cancel) Cancel();
    }

    private static void Complete(IntPtr pointer, IntPtr result)
    {
        // Native guarantees one callback for a non-null start. The GCHandle remains
        // live even after cancel/destroy; no managed exception may cross this boundary.
        NativeOperation? state = null;
        try
        {
            state = (NativeOperation)GCHandle.FromIntPtr(pointer).Target!;
            state.Receive(result);
        }
        catch
        {
            state?.Finish(null, new LicenseException(LicenseErrorCode.UnexpectedProviderResponse));
        }
    }

    private void Receive(IntPtr result)
    {
        PolarReply? value = null;
        Exception? failure = null;
        try { value = native.Consume(result); }
        catch (LicenseException error) { failure = error; }
        catch { failure = new LicenseException(LicenseErrorCode.UnexpectedProviderResponse); }
        Finish(value, failure);
    }

    private void Finish(PolarReply? result, Exception? failure)
    {
        OperationHandle? owned;
        CancellationTokenRegistration registered;
        GCHandle released;
        lock (gate)
        {
            if (state == State.Completed) return;
            state = State.Completed;
            owned = operation;
            operation = null;
            registered = registration;
            released = context;
            context = default;
        }
        // Unregister never waits for a cancellation callback that may be in a native
        // call completing us. SafeHandle leases keep concurrent cancel/dispose safe.
        registered.Unregister();
        try { owned?.Dispose(); }
        finally
        {
            if (released.IsAllocated) { released.Free(); Interlocked.Decrement(ref contexts); }
            onCompleted(this);
        }
        // Rust decides whether cancellation or a completed server response wins. Do not
        // discard a successful activation merely because the host token is now cancelled.
        // Typed cancellation metadata lets the core manager reconcile durable mutations.
        if (failure is not null) source.TrySetException(NativeFailure.Normalize(failure));
        else if (result is { } value) source.TrySetResult(value);
        else source.TrySetException(new LicenseException(LicenseErrorCode.UnexpectedProviderResponse));
    }

    private void Cancel()
    {
        OperationHandle? current;
        lock (gate)
        {
            if (state is State.Completed or State.DestroyRequested) return;
            state = State.CancelRequested;
            current = operation;
        }
        try { current?.Cancel(); }
        catch
        {
            // Cancellation is best effort. Never unwind into CancellationTokenSource
            // or free the foreign context while its native completion is still pending.
        }
    }

    internal void Destroy()
    {
        OperationHandle? current;
        lock (gate)
        {
            if (state == State.Completed) return;
            state = State.DestroyRequested;
            current = operation;
            operation = null;
        }
        // Destroy requests cancellation; only the eventual callback frees the context.
        current?.Dispose();
    }
}
