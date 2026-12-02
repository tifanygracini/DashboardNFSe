// Robô de NFS-e na nuvem, parte 1: identidade do robô, registro de imagens, contêiner dos XMLs e permissões.
// Implantado pelo infra/implantar-robo.ps1 (não rode sozinho). Pode rodar de novo: só cria o que falta.

@description('Região dos recursos novos')
param location string = resourceGroup().location
param nomeIdentidade string = 'id-nfse-robo'
@description('Nome do Azure Container Registry (único no Azure inteiro)')
param nomeAcr string = 'acrinformenfse'
param nomeKeyVault string = 'kv-informe'
param nomeStorage string = 'stinformearquivos'
param conteinerXml string = 'nfse-xml'
@description('Object id da entidade de serviço do GitHub Actions (github-portal-informe); vazio = sem permissão de deploy')
param githubPrincipalId string = ''

var papeis = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  contributor: 'b24988ac-6180-42a0-ab88-20f7382dd24c'
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  storageBlobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
}

resource identidade 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: nomeIdentidade
  location: location
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: nomeAcr
  location: location
  sku: { name: 'Basic' }
  properties: {
    adminUserEnabled: false
  }
}

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: nomeKeyVault
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: nomeStorage
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' existing = {
  parent: storage
  name: 'default'
}

resource conteiner 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: conteinerXml
  properties: {
    publicAccess: 'None'
  }
}

// robô: baixa a própria imagem, lê os segredos (certificado, banco, Acessórias, Resend) e grava os XMLs
resource puxarImagem 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, identidade.id, papeis.acrPull)
  scope: acr
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', papeis.acrPull)
    principalId: identidade.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource lerSegredos 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, identidade.id, papeis.keyVaultSecretsUser)
  scope: kv
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', papeis.keyVaultSecretsUser)
    principalId: identidade.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource gravarXmls 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(conteiner.id, identidade.id, papeis.storageBlobDataContributor)
  scope: conteiner
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', papeis.storageBlobDataContributor)
    principalId: identidade.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// GitHub Actions: constrói a imagem no registro (az acr build)
resource githubAcr 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(githubPrincipalId)) {
  name: guid(acr.id, githubPrincipalId, papeis.contributor)
  scope: acr
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', papeis.contributor)
    principalId: githubPrincipalId
    principalType: 'ServicePrincipal'
  }
}

output identidadeId string = identidade.id
output identidadeClientId string = identidade.properties.clientId
output acrServidor string = acr.properties.loginServer
