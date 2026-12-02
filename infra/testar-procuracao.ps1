# Teste da coleta por procuração, disparado no próprio job da nuvem: roda o robô só para as empresas indicadas
# (sem ler o Acessórias) e mostra o resultado de cada uma.
#
# Uso (PowerShell, depois de "az login"):
#   powershell -ExecutionPolicy Bypass -File infra\testar-procuracao.ps1 -Com 12345678000190 -Sem 98765432000110
#
# Esperado: a empresa COM procuração termina "ok" (com as notas baixadas) e a SEM procuração termina
# "sem_procuracao". As duas aparecem também no painel (coluna Procuração).
#
# Como funciona: põe a variável NFSE_ROBO_EMPRESAS no job, dispara uma execução e tira a variável logo em
# seguida (a execução já começou com ela; as próximas execuções agendadas voltam a rodar todas as empresas).

param(
    [Parameter(Mandatory = $true)][string[]]$Com,
    [string[]]$Sem = @(),
    [string]$Grupo = "portal-informe-producao",
    [string]$Job = "nfse-robo",
    [int]$EsperarMinutos = 20
)

$ErrorActionPreference = "Stop"
# o executável do Azure CLI (az.cmd), e não uma função ou alias com o mesmo nome
$AzCli = (Get-Command az -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
function Invoke-AzCli {
    $saida = & $AzCli @args
    if ($LASTEXITCODE -ne 0) { throw "falhou: az $($args -join ' ')" }
    return $saida
}
function SoDigitos([string]$c) { return ($c -replace "\D", "") }

$cnpjs = @($Com + $Sem | ForEach-Object { SoDigitos $_ } | Where-Object { $_ })
$lista = $cnpjs -join ","
Write-Host "Empresas do teste: $lista"

Invoke-AzCli config set extension.use_dynamic_install=yes_without_prompt 2>$null | Out-Null
$existe = (& $AzCli containerapp job list -g $Grupo --query "[?name=='$Job'].name" -o tsv 2>$null) -eq $Job
if (-not $existe) {
    Write-Host "O job '$Job' ainda não existe no grupo $Grupo. Crie antes com: infra\implantar-robo.ps1 -EmailAlerta <e-mail>" -ForegroundColor Red
    exit 1
}
Invoke-AzCli containerapp job update -n $Job -g $Grupo --set-env-vars "NFSE_ROBO_EMPRESAS=$lista" -o none
try {
    $execucao = Invoke-AzCli containerapp job start -n $Job -g $Grupo --query name -o tsv
    Write-Host "Execução iniciada: $execucao"
}
finally {
    Invoke-AzCli containerapp job update -n $Job -g $Grupo --remove-env-vars NFSE_ROBO_EMPRESAS -o none
}

$limite = (Get-Date).AddMinutes($EsperarMinutos)
do {
    Start-Sleep -Seconds 20
    $estado = Invoke-AzCli containerapp job execution show -n $Job -g $Grupo --job-execution-name $execucao --query properties.status -o tsv
    Write-Host ("{0:HH:mm:ss} {1}" -f (Get-Date), $estado)
} while ($estado -in @("Running", "Processing", "Pending") -and (Get-Date) -lt $limite)

Write-Host ""
if ($estado -eq "Succeeded") {
    Write-Host "Execução terminou bem. Confira a situação de cada empresa:" -ForegroundColor Green
}
else {
    Write-Host "Execução terminou como '$estado'. Se o robô chegou a rodar, o e-mail de alerta traz o motivo." -ForegroundColor Yellow
}
Write-Host "  - painel NFS-e: busque cada CNPJ; a coluna Procuração mostra 'ok' ou 'sem procuração';"
Write-Host "  - log completo: Portal do Azure > $Job > Histórico de execuções > $execucao > Logs do console."
