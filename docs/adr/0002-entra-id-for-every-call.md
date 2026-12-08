# Entra ID for every call

All code authenticates with Microsoft Entra ID: `DefaultAzureCredential` for the
postdeploy hook's SDK calls, the signed-in Azure CLI session for its Logistics
agent log read and scoped Azure ownership/Foundry version-inventory reads, and
a user-assigned managed identity for the Logistics agent. The recovery reads
reuse CI cleanup's bounded, captured CLI adapter; they do not acquire a Graph
token or delete directory objects. Local teardown uses the operator's Azure CLI
sign-in; CI retains its OIDC Azure CLI sign-in and never substitutes an operator.
No API key is read, stored or used anywhere. Copilot Studio's Foundry connection
supports only "Microsoft Entra ID User Login", so the demo depends on Entra RBAC
(the Foundry User role) either way. Adding key-based client configuration would
add a secret to manage for no gain.

The subscription's policy disables key-based authentication by default. Every resource carries the `SecurityControl=Ignore` tag, which stops the tenant's `CognitiveServices_LocalAuth_Modify` policy from rewriting it, and `disableLocalAuth` stays `false`. Nothing in the demo relies on local auth being enabled.
