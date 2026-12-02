# ALTERNATIVA LOCAL. Em produção o robô roda no job da nuvem (docs/robo-nuvem.md) e esta tarefa deve ser
# removida do computador do escritório.
#
# Cria (ou atualiza) a Tarefa Agendada do robô de NFS-e, com o usuário do Windows que executar este script:
#   nfse-robo-diario    dias úteis no horário escolhido (Acessórias + ADN de todas as empresas)
#
# Desde a coleta por procuração não há mais varredura de certificados: o robô usa só o certificado da
# Informe, guardado no Azure Key Vault. Se ainda existir a tarefa mensal antiga (nfse-certificados-mensal),
# este script a remove.
#
# Uso (PowerShell normal, sem "Executar como administrador", na pasta do projeto):
#   powershell -ExecutionPolicy Bypass -File scripts\agendar.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\agendar.ps1 -Hora 07:30 -TestarAgora
#
# Conferir:  Get-ScheduledTask -TaskName "nfse-*" | Get-ScheduledTaskInfo
# Remover:   Unregister-ScheduledTask -TaskName "nfse-robo-diario" -Confirm:$false
#
# A tarefa roda com o usuário conectado ao Windows (basta a sessão aberta, mesmo com a tela bloqueada),
# porque o acesso ao Key Vault pelo "az login" fica guardado no perfil desse usuário. Com um aplicativo
# registrado (AZURE_CLIENT_ID, AZURE_TENANT_ID e AZURE_CLIENT_SECRET nas variáveis do usuário) vale o mesmo.

param(
    [string]$Hora = "07:00",
    [string]$NomeTarefa = "nfse-robo-diario",
    [string]$NomeTarefaAntiga = "nfse-certificados-mensal",
    [switch]$TestarAgora
)

$ErrorActionPreference = "Stop"
$Raiz = Split-Path -Parent $PSScriptRoot
$rodar = Join-Path $PSScriptRoot "rodar-robo.ps1"
$usuarioWindows = "$env:USERDOMAIN\$env:USERNAME"

$exe = @("venv", ".venv") |
    ForEach-Object { Join-Path $Raiz "$_\Scripts\nfse-baixar.exe" } |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $exe) {
    Write-Host "Não achei venv\Scripts\nfse-baixar.exe em $Raiz." -ForegroundColor Red
    Write-Host "Rode antes: venv\Scripts\python -m pip install -e `".[azure]`""
    exit 1
}
try { $inicio = [datetime]::ParseExact($Hora, "HH:mm", $null) }
catch { Write-Host "Hora inválida. Use o formato HH:mm, por exemplo 08:00." -ForegroundColor Red; exit 1 }

$acao = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $Raiz `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$rodar`""
$gatilho = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $inicio
$usuario = New-ScheduledTaskPrincipal -UserId $usuarioWindows -LogonType Interactive -RunLevel Limited
$config = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4) `
    -MultipleInstances IgnoreNew
# StartWhenAvailable: se o computador estava desligado no horário, roda assim que a sessão abrir.
# ExecutionTimeLimit: se travar (ADN fora do ar, por exemplo), o Windows encerra depois de 4 horas (são centenas de empresas).

Register-ScheduledTask -TaskName $NomeTarefa -Action $acao -Trigger $gatilho -Principal $usuario `
    -Settings $config -Description "Acessórias + NFS-e do ADN de todas as empresas (procuração, certificado da Informe)" `
    -Force | Out-Null

Write-Host "Tarefa '$NomeTarefa' criada: dias úteis às $Hora, usuário $env:USERNAME." -ForegroundColor Green
Write-Host "Logs de cada execução: $Raiz\logs\robo-AAAA-MM-DD.log"

if (Get-ScheduledTask -TaskName $NomeTarefaAntiga -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $NomeTarefaAntiga -Confirm:$false
    Write-Host "Tarefa antiga '$NomeTarefaAntiga' (varredura de certificados) removida." -ForegroundColor Yellow
}

if ($TestarAgora) {
    Start-ScheduledTask -TaskName $NomeTarefa
    Write-Host "Execução de teste iniciada. Acompanhe o log de hoje na pasta logs."
}
