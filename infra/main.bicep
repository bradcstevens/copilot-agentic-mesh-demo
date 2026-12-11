targetScope = 'subscription'

param environmentName string
param location string
param mcpServerExists bool = false
param a2aAgentExists bool = false
param principalId string
@allowed(['User', 'ServicePrincipal'])
param principalType string = 'User'
param demoUserPrincipalId string = ''
@description('Opt in to project-wide Foundry trace collection in Application Insights.')
param enableFoundryMonitoring bool = false
@minValue(1)
param modelCapacity int = 100

var tags = {
  'azd-env-name': environmentName
  SecurityControl: 'Ignore'
}

resource resourceGroup 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: 'rg-${environmentName}'
  location: location
  tags: tags
}

module resources './resources.bicep' = {
  name: 'front-door-resources'
  scope: resourceGroup
  params: {
    environmentName: environmentName
    location: location
    tags: tags
    mcpServerExists: mcpServerExists
    a2aAgentExists: a2aAgentExists
    principalId: principalId
    principalType: principalType
    demoUserPrincipalId: demoUserPrincipalId
    enableFoundryMonitoring: enableFoundryMonitoring
    modelCapacity: modelCapacity
  }
}

output AZURE_RESOURCE_GROUP string = resourceGroup.name
output AZURE_CONTAINER_REGISTRY_ENDPOINT string = resources.outputs.registryLoginServer
output AZURE_CONTAINER_REGISTRY_NAME string = resources.outputs.registryName
output AZURE_CONTAINER_APPS_ENVIRONMENT_ID string = resources.outputs.environmentId
output SERVICE_MCP_SERVER_NAME string = resources.outputs.mcpServerName
output SERVICE_MCP_SERVER_URI string = resources.outputs.mcpServerUri
output SERVICE_A2A_AGENT_NAME string = resources.outputs.a2aAgentName
output SERVICE_A2A_AGENT_URI string = resources.outputs.a2aAgentUri
output AZURE_AI_PROJECT_ENDPOINT string = resources.outputs.projectEndpoint
output AZURE_AI_MODEL_DEPLOYMENT_NAME string = resources.outputs.modelDeploymentName
output AZURE_AI_ACCOUNT_NAME string = resources.outputs.foundryAccountName
output AZURE_AI_PROJECT_NAME string = resources.outputs.foundryProjectName
