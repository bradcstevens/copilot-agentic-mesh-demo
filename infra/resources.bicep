param environmentName string
param location string
param tags object
param mcpServerExists bool
param a2aAgentExists bool
param principalId string
param principalType string
param demoUserPrincipalId string
param modelCapacity int
param enableFoundryMonitoring bool = false

var suffix = uniqueString(subscription().id, resourceGroup().id)

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-${environmentName}'
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource mcpIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${environmentName}-mcp-server'
  location: location
  tags: tags
}

resource a2aIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${environmentName}-a2a-agent'
  location: location
  tags: tags
}

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: 'ai-${environmentName}-${suffix}'
  location: location
  tags: tags
  kind: 'AIServices'
  sku: {name: 'S0'}
  identity: {type: 'SystemAssigned'}
  properties: {
    allowProjectManagement: true
    customSubDomainName: 'ai-${environmentName}-${suffix}'
    publicNetworkAccess: 'Enabled'
    disableLocalAuth: false
  }
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' = {
  parent: foundry
  name: 'front-door-project'
  location: location
  tags: tags
  identity: {type: 'SystemAssigned'}
  properties: {
    displayName: 'Caldova Provisions'
    description: 'Caldova Provisions Front Door demo agents'
  }
  // Foundry rejects concurrent model and project writes on the same account.
  dependsOn: [model]
}

resource model 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundry
  name: 'gpt-5-mini'
  sku: {
    name: 'GlobalStandard'
    capacity: modelCapacity
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: 'gpt-5-mini'
      version: '2025-08-07'
    }
    versionUpgradeOption: 'NoAutoUpgrade'
  }
}

var foundryUserRole = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '53ca6127-db72-4b80-b1b0-d745d6d5456d')
var foundryPrincipals = [
  {id: principalId, type: principalType}
  {id: a2aIdentity.properties.principalId, type: 'ServicePrincipal'}
  {id: project.identity.principalId, type: 'ServicePrincipal'}
]

resource foundryUsers 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for index in range(0, 3): {
  name: guid(foundry.id, string(index), foundryUserRole)
  scope: foundry
  properties: {
    roleDefinitionId: foundryUserRole
    principalId: foundryPrincipals[index].id
    principalType: foundryPrincipals[index].type
  }
}]

resource demoUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(demoUserPrincipalId)) {
  name: guid(foundry.id, demoUserPrincipalId, foundryUserRole)
  scope: foundry
  properties: {
    roleDefinitionId: foundryUserRole
    principalId: demoUserPrincipalId
    principalType: 'User'
  }
}

module monitoring './monitoring.bicep' = if (enableFoundryMonitoring) {
  name: 'foundry-monitoring'
  params: {
    environmentName: environmentName
    location: location
    tags: tags
    foundryAccountName: foundry.name
    foundryProjectName: project.name
    workspaceName: workspace.name
  }
}

module stack 'br/public:avm/ptn/azd/container-apps-stack:0.4.0' = {
  name: 'container-apps-stack'
  params: {
    location: location
    tags: tags
    containerAppsEnvironmentName: 'cae-${environmentName}'
    containerRegistryName: 'crfrontdoor${suffix}'
    logAnalyticsWorkspaceName: workspace.name
    publicNetworkAccess: 'Enabled'
    acrSku: 'Basic'
    zoneRedundant: false
    enableTelemetry: false
  }
}

module mcpServer 'br/public:avm/ptn/azd/container-app-upsert:0.4.0' = {
  name: 'mcp-server'
  params: {
    name: 'ca-${environmentName}-mcp-server'
    location: location
    tags: union(tags, {'azd-service-name': 'mcp-server'})
    containerAppsEnvironmentName: stack.outputs.environmentName
    containerRegistryName: stack.outputs.registryName
    identityType: 'UserAssigned'
    identityName: mcpIdentity.name
    identityPrincipalId: mcpIdentity.properties.principalId
    userAssignedIdentityResourceId: mcpIdentity.id
    exists: mcpServerExists
    targetPort: 8080
    external: true
    containerMinReplicas: 1
    containerMaxReplicas: 1
    enableTelemetry: false
  }
}

module a2aAgent 'br/public:avm/ptn/azd/container-app-upsert:0.4.0' = {
  name: 'a2a-agent'
  params: {
    name: 'ca-${environmentName}-a2a-agent'
    location: location
    tags: union(tags, {'azd-service-name': 'a2a-agent'})
    containerAppsEnvironmentName: stack.outputs.environmentName
    containerRegistryName: stack.outputs.registryName
    identityType: 'UserAssigned'
    identityName: a2aIdentity.name
    identityPrincipalId: a2aIdentity.properties.principalId
    userAssignedIdentityResourceId: a2aIdentity.id
    exists: a2aAgentExists
    targetPort: 8080
    external: true
    containerMinReplicas: 1
    containerMaxReplicas: 1
    env: [
      {name: 'AZURE_AI_PROJECT_ENDPOINT', value: project.properties.endpoints['AI Foundry API']}
      {name: 'AZURE_AI_MODEL_DEPLOYMENT_NAME', value: model.name}
      {name: 'AZURE_CLIENT_ID', value: a2aIdentity.properties.clientId}
    ]
    enableTelemetry: false
  }
}

output registryLoginServer string = stack.outputs.registryLoginServer
output registryName string = stack.outputs.registryName
output environmentId string = stack.outputs.environmentResourceId
output mcpServerName string = mcpServer.outputs.name
output mcpServerUri string = mcpServer.outputs.uri
output a2aAgentName string = a2aAgent.outputs.name
output a2aAgentUri string = a2aAgent.outputs.uri
output projectEndpoint string = project.properties.endpoints['AI Foundry API']
output modelDeploymentName string = model.name
output foundryAccountName string = foundry.name
output foundryProjectName string = project.name
