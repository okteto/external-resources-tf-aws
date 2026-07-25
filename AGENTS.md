## Verifying changes

This project deploys to Okteto. Never verify locally, always use Okteto. 

After implementing any change, verify it in an Okteto environment: deploy with `okteto deploy --wait` and run the test containers defined in `okteto.yaml` with `okteto test`. Use the okteto skill for all environment work. Create a new namespace with a name that matches the branch and always use that namespace on every okteto command. 

When opening pull requests, only include the files that were modified during this session. Ignore any previous changes.
