// Robô de NFS-e na nuvem, parte 2: ambiente e job agendado do Azure Container Apps, e o alerta por e-mail.
// Implantado pelo infra/implantar-robo.ps1 depois da parte 1 (robo-base.bicep).

param location string = resourceGroup().location
param nomeAmbiente string = 'cae-informe'
param nomeJob string = 'nfse-robo'
param nomeWorkspace string = 'log-informe'
param identidadeId string
param identidadeClientId string
param acrServidor string
@description('Imagem completa, ex.: acrinformenfse.azurecr.io/nfse-robo:latest')
param imagem string
@description('Quando o job roda, em UTC (Brasília = UTC-3). Padrão: todo dia às 07:00 de Brasília')
param cron string = '0 10 * * *'
#disable-next-line no-hardcoded-env-urls
param keyVaultUri string = 'https://kv-informe.vault.azure.net'
param nomeCertificado string = 'certificado-informe'
param segredoBanco string = 'nfse-robo-database-url'
param segredoAcessorias string = 'acessorias-api-token'
param segredoResend string = 'RESEND-API-KEY'
#disable-next-line no-hardcoded-env-urls
param blobUrl string = 'https://stinformearquivos.blob.core.windows.net'
param conteinerXml string = 'nfse-xml'
param campoDominio string = ''
param paralelo string = '4'
@description('E-mail do desenvolvedor que recebe os alertas de falha')
param emailAlerta string
param remetenteAlerta string = 'Robô NFS-e <nao-responda@informecontabil.cnt.br>'
param githubPrincipalId string = ''

var contributor = 'b24988ac-6180-42a0-ab88-20f7382dd24c'
var kv = keyVaultUri // sem barra no fim

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: nomeWorkspace
}

resource ambiente 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: nomeAmbiente
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: workspace.properties.customerId
        sharedKey: workspace.listKeys().primarySharedKey
      }
    }
  }
}

resource job 'Microsoft.App/jobs@2024-03-01' = {
  name: nomeJob
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identidadeId}': {} }
  }
  properties: {
    environmentId: ambiente.id
    configuration: {
      triggerType: 'Schedule'
      replicaTimeout: 14400 // 4 horas: a primeira carga de centenas de empresas é longa
      replicaRetryLimit: 0  // sem nova tentativa automática: a falha vira alerta
      scheduleTriggerConfig: {
        cronExpression: cron
        parallelism: 1
        replicaCompletionCount: 1
      }
      registries: [
        { server: acrServidor, identity: identidadeId }
      ]
      secrets: [
        { name: 'database-url', keyVaultUrl: '${kv}/secrets/${segredoBanco}', identity: identidadeId }
        { name: 'acessorias-token', keyVaultUrl: '${kv}/secrets/${segredoAcessorias}', identity: identidadeId }
        { name: 'resend-api-key', keyVaultUrl: '${kv}/secrets/${segredoResend}', identity: identidadeId }
      ]
    }
    template: {
      containers: [
        {
          name: 'robo'
          image: imagem
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'AZURE_CLIENT_ID', value: identidadeClientId } // DefaultAzureCredential usa esta identidade
            { name: 'NFSE_DATABASE_URL', secretRef: 'database-url' }
            { name: 'ACESSORIAS_API_TOKEN', secretRef: 'acessorias-token' }
            { name: 'ACESSORIAS_CAMPO_DOMINIO', value: campoDominio }
            { name: 'NFSE_KEYVAULT_URL', value: kv }
            { name: 'NFSE_CERT_KEYVAULT', value: nomeCertificado }
            { name: 'NFSE_BLOB_URL', value: blobUrl }
            { name: 'NFSE_BLOB_CONTAINER', value: conteinerXml }
            { name: 'ADN_AMBIENTE', value: 'producao' }
            { name: 'NFSE_PARALELO', value: paralelo }
            { name: 'NFSE_ALERTA_EMAIL', value: emailAlerta }
            { name: 'NFSE_ALERTA_REMETENTE', value: remetenteAlerta }
            { name: 'RESEND_API_KEY', secretRef: 'resend-api-key' }
          ]
        }
      ]
    }
  }
}

// GitHub Actions: troca a imagem do job a cada deploy (az containerapp job update)
resource githubJob 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(githubPrincipalId)) {
  name: guid(job.id, githubPrincipalId, contributor)
  scope: job
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', contributor)
    principalId: githubPrincipalId
    principalType: 'ServicePrincipal'
  }
}

resource githubAmbiente 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(githubPrincipalId)) {
  name: guid(ambiente.id, githubPrincipalId, contributor)
  scope: ambiente
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', contributor)
    principalId: githubPrincipalId
    principalType: 'ServicePrincipal'
  }
}

// ---------------------------------------------------------------- alerta por e-mail
// O próprio robô manda e-mail (Resend) quando falha com o contêiner de pé. Este alerta cobre o resto: job que
// não rodou, travou, foi encerrado pelo limite de 4 horas ou não conseguiu baixar a imagem. Toda execução
// bem-sucedida escreve NFSE_ROBO_OK no log; se ela não aparece em 26 horas, o desenvolvedor recebe e-mail.
resource grupoAcao 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: 'ag-nfse-robo'
  location: 'Global'
  properties: {
    groupShortName: 'nfse-robo'
    enabled: true
    emailReceivers: [
      { name: 'desenvolvedor', emailAddress: emailAlerta, useCommonAlertSchema: true }
    ]
  }
}

var consulta = '''
union isfuzzy=true
    (ContainerAppConsoleLogs_CL | extend Texto = tostring(column_ifexists('Log_s', ''))),
    (ContainerAppConsoleLogs | extend Texto = tostring(column_ifexists('Log', '')))
| where TimeGenerated > ago(26h)
| where Texto contains 'NFSE_ROBO_OK'
'''

resource alertaSemExecucao 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = {
  name: 'nfse-robo-sem-execucao-ok'
  location: location
  properties: {
    displayName: 'Robô NFS-e: nenhuma execução bem-sucedida em 26 horas'
    description: 'O job ${nomeJob} não registrou NFSE_ROBO_OK no log nas últimas 26 horas. Veja o histórico de execuções do job no Portal do Azure.'
    severity: 1
    enabled: true
    evaluationFrequency: 'PT1H'
    windowSize: 'P2D'
    scopes: [ workspace.id ]
    skipQueryValidation: true // a tabela de logs só existe depois da primeira execução
    criteria: {
      allOf: [
        {
          query: consulta
          timeAggregation: 'Count'
          operator: 'LessThan'
          threshold: 1
          failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
        }
      ]
    }
    autoMitigate: true
    actions: {
      actionGroups: [ grupoAcao.id ]
    }
  }
}

output job string = job.name
