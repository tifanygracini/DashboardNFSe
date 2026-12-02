# Cria (ou atualiza) o robô de NFS-e na nuvem: job agendado do Azure Container Apps, registro de imagens,
# identidade gerenciada, contêiner dos XMLs no Blob Storage e alerta por e-mail ao desenvolvedor.
# Pode rodar de novo quantas vezes precisar: só cria o que falta e atualiza o resto.
#
# Uso (PowerShell, na raiz do projeto, depois de "az login" com uma conta Proprietária do grupo):
#   powershell -ExecutionPolicy Bypass -File infra\implantar-robo.ps1 -EmailAlerta dev@exemplo.com
#   ... -Horario "0 10 * * *"     cron em UTC (o padrão é 10:00 UTC = 07:00 de Brasília, todo dia)
#   ... -SemConstruir             não constrói a imagem (mantém a que o job já usa)
#
# Antes, no Key Vault kv-informe (veja docs/robo-nuvem.md):
#   - segredo nfse-robo-database-url: URL do banco com o usuário nfse_robo (obrigatório)
#   - certificado certificado-informe: e-CNPJ da Informe (o job até é criado sem ele, mas falha ao rodar)
# Os segredos acessorias-api-token e RESEND-API-KEY já existem no cofre.

param(
    [Parameter(Mandatory = $true)][string]$EmailAlerta,
    [string]$Grupo = "portal-informe-producao",
    [string]$Acr = "acrinformenfse",
    [string]$Horario = "0 10 * * *",
    [string]$CampoDominio = "",
    [string]$GithubApp = "github-portal-informe",
    [switch]$SemConstruir
)

$ErrorActionPreference = "Stop"
# o executável do Azure CLI (az.cmd), e não uma função ou alias com o mesmo nome
$AzCli = (Get-Command az -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$Raiz = Split-Path -Parent $PSScriptRoot
$Infra = $PSScriptRoot
$Cofre = "kv-informe"
$Job = "nfse-robo"

function Passo($texto) { Write-Host "`n== $texto" -ForegroundColor Cyan }
function Invoke-AzCli {
    # chama o az e para no primeiro erro (o az.cmd não lança exceção sozinho)
    $saida = & $AzCli @args
    if ($LASTEXITCODE -ne 0) { throw "falhou: az $($args -join ' ')" }
    return $saida
}
function ParametrosJson([hashtable]$valores) {
    # parâmetros por arquivo: o az.cmd passa pelo cmd.exe, que estraga espaços, '*', '<', '>' e ';'
    $p = @{}
    foreach ($k in $valores.Keys) { $p[$k] = @{ value = $valores[$k] } }
    $arq = Join-Path ([IO.Path]::GetTempPath()) ("nfse-robo-{0}.json" -f [guid]::NewGuid())
    @{ '$schema' = "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#"
       contentVersion = "1.0.0.0"; parameters = $p } | ConvertTo-Json -Depth 5 |
        ForEach-Object { [IO.File]::WriteAllText($arq, $_, (New-Object Text.UTF8Encoding $false)) }  # UTF-8 sem BOM
    return $arq
}

Passo "Conta e assinatura"
$conta = Invoke-AzCli account show --query "{assinatura:name, usuario:user.name}" -o json | ConvertFrom-Json
Write-Host "Assinatura: $($conta.assinatura)  Usuário: $($conta.usuario)"

Invoke-AzCli config set extension.use_dynamic_install=yes_without_prompt 2>$null | Out-Null

Passo "Provedores do Azure (Container Apps e Container Registry)"
foreach ($prov in "Microsoft.App", "Microsoft.ContainerRegistry", "Microsoft.OperationalInsights") {
    $estado = Invoke-AzCli provider show -n $prov --query registrationState -o tsv
    if ($estado -ne "Registered") {
        Write-Host "Registrando $prov (leva alguns minutos)..."
        Invoke-AzCli provider register -n $prov --wait | Out-Null
    }
}

Passo "Segredos no Key Vault $Cofre"
$nomes = @()
try { $nomes = Invoke-AzCli keyvault secret list --vault-name $Cofre --query "[].name" -o json | ConvertFrom-Json }
catch { Write-Host "Não consegui listar os segredos (falta o papel Key Vault Secrets User?). Seguindo sem conferir." -ForegroundColor Yellow }
if ($nomes) {
    foreach ($s in "nfse-robo-database-url", "acessorias-api-token", "RESEND-API-KEY") {
        if ($nomes -notcontains $s) {
            Write-Host "Falta o segredo '$s' no $Cofre. Crie-o antes (docs/robo-nuvem.md, passo 1) e rode de novo." -ForegroundColor Red
            exit 1
        }
    }
}
# o certificado não aparece na lista de segredos (o Key Vault esconde o segredo que acompanha um certificado)
& $AzCli keyvault certificate show --vault-name $Cofre --name certificado-informe --query id -o tsv 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "AVISO: o certificado 'certificado-informe' não está no cofre (ou sua conta não pode lê-lo). O job será criado, mas vai falhar (e avisar por e-mail) até ele ser importado." -ForegroundColor Yellow
}
else { Write-Host "Certificado 'certificado-informe' encontrado no cofre." }

Passo "Entidade de serviço do GitHub Actions ($GithubApp)"
$github = Invoke-AzCli ad sp list --display-name $GithubApp --query "[0].id" -o tsv
if (-not $github) { Write-Host "Não achei '$GithubApp': o deploy automático pelo GitHub ficará sem permissão." -ForegroundColor Yellow; $github = "" }

Passo "Parte 1: identidade, registro de imagens, contêiner nfse-xml e permissões"
$arq = ParametrosJson @{ nomeAcr = $Acr; githubPrincipalId = $github }
$base = Invoke-AzCli deployment group create -g $Grupo -n nfse-robo-base -f (Join-Path $Infra "robo-base.bicep") `
    -p "@$arq" --query properties.outputs -o json | ConvertFrom-Json
Remove-Item $arq
$identidadeId = $base.identidadeId.value
$clientId = $base.identidadeClientId.value
$servidor = $base.acrServidor.value
Write-Host "Identidade: $clientId   Registro: $servidor"

$existe = (& $AzCli containerapp job list -g $Grupo --query "[?name=='$Job'].name" -o tsv 2>$null) -eq $Job
if ($SemConstruir -and $existe) {
    $imagem = Invoke-AzCli containerapp job show -n $Job -g $Grupo --query "properties.template.containers[0].image" -o tsv
    Write-Host "Mantendo a imagem atual: $imagem"
}
else {
    Passo "Construindo a imagem no Azure Container Registry (sem Docker local; alguns minutos)"
    $versao = (git -C $Raiz rev-parse --short HEAD 2>$null)
    if (-not $versao) { $versao = Get-Date -Format "yyyyMMddHHmm" }
    # Sem acompanhar o log pelo terminal: no Windows, o az acr build costuma sair com erro ao imprimir o log
    # (acentuação do console) mesmo quando a imagem foi construída. O resultado vem da situação da construção.
    $env:PYTHONIOENCODING = "utf-8"
    $run = Invoke-AzCli acr build --registry $Acr --image "nfse-robo:$versao" --image "nfse-robo:latest" --no-logs `
        --query runId -o tsv $Raiz
    if (-not $run) { $run = Invoke-AzCli acr task list-runs --registry $Acr --top 1 --query "[0].runId" -o tsv }
    Write-Host "Construção $run iniciada no registro."
    do {
        Start-Sleep -Seconds 15
        $situacao = Invoke-AzCli acr task show-run --registry $Acr --run-id $run --query status -o tsv
        Write-Host ("{0:HH:mm:ss} {1}" -f (Get-Date), $situacao)
    } while ($situacao -in @("Queued", "Started", "Running"))
    if ($situacao -ne "Succeeded") {
        Write-Host "A construção da imagem terminou como '$situacao'. Log: az acr task logs --registry $Acr --run-id $run" -ForegroundColor Red
        exit 1
    }
    $imagem = "$servidor/nfse-robo:$versao"
}

Passo "Esperando as permissões novas valerem (1 minuto)"
Start-Sleep -Seconds 60

Passo "Parte 2: ambiente, job agendado ($Horario UTC) e alerta por e-mail para $EmailAlerta"
$arq = ParametrosJson @{
    identidadeId = $identidadeId; identidadeClientId = $clientId; acrServidor = $servidor; imagem = $imagem
    cron = $Horario; emailAlerta = $EmailAlerta; campoDominio = $CampoDominio; githubPrincipalId = $github
}
Invoke-AzCli deployment group create -g $Grupo -n nfse-robo-job -f (Join-Path $Infra "robo-job.bicep") -p "@$arq" -o none
Remove-Item $arq

Write-Host "`nPronto. O job '$Job' roda todo dia em '$Horario' (UTC)." -ForegroundColor Green
Write-Host "O grupo de ações 'ag-nfse-robo' manda um e-mail de confirmação para $EmailAlerta (não precisa responder)."
Write-Host "Teste da procuração:  powershell -ExecutionPolicy Bypass -File infra\testar-procuracao.ps1 -Com <CNPJ> -Sem <CNPJ>"
Write-Host "Rodar o robô completo agora:  az containerapp job start -n $Job -g $Grupo"
