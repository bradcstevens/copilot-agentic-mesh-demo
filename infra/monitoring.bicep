targetScope = 'resourceGroup'

param environmentName string
param location string
param foundryAccountName string
param foundryProjectName string
param workspaceName string
param tags object = {
  'azd-env-name': environmentName
  SecurityControl: 'Ignore'
}

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: workspaceName
}

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = {
  name: foundryAccountName
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' existing = {
  parent: foundry
  name: foundryProjectName
}

resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-${environmentName}'
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    DisableLocalAuth: true
  }
}

var metricsPublisherRole = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '3913510d-42f4-4e42-8a64-420c390055eb')

resource publisher 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(insights.id, project.id, metricsPublisherRole)
  scope: insights
  properties: {
    roleDefinitionId: metricsPublisherRole
    principalId: project.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

// ARM retains the documented auth type missing from Bicep's connection discriminator.
module connection './monitoring-connection.json' = {
  name: 'foundry-monitoring-connection'
  params: {
    foundryAccountName: foundry.name
    foundryProjectName: project.name
    applicationInsightsResourceId: insights.id
    applicationInsightsConnectionString: insights.properties.ConnectionString
  }
  dependsOn: [publisher]
}
