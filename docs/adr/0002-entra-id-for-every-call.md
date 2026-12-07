# Entra ID for every call

All code authenticates with Microsoft Entra ID: `DefaultAzureCredential` in the postdeploy hook, the signed-in Azure CLI session for the hook's `az containerapp logs show` read of the Logistics agent's log, and a user-assigned managed identity for the Logistics agent. No API key is read, stored or used anywhere. Copilot Studio's Foundry connection supports only "Microsoft Entra ID User Login", so the demo depends on Entra RBAC (the Foundry User role) either way. Adding key-based client configuration would add a secret to manage for no gain.

The subscription's policy disables key-based authentication by default. Every resource carries the `SecurityControl=Ignore` tag, which stops the tenant's `CognitiveServices_LocalAuth_Modify` policy from rewriting it, and `disableLocalAuth` stays `false`. Nothing in the demo relies on local auth being enabled.
