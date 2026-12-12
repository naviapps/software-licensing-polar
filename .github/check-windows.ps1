# Use the locked core even if a development override is present on the worker.
Remove-Item Env:SoftwareLicensingProject -ErrorAction SilentlyContinue
python -B -m distribution.verify_bindings --source-only
