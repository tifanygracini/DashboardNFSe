# Imagem do robô de NFS-e, executada pelo job agendado do Azure Container Apps (nfse-robo).
# Não leva o painel web (que roda no App Service informe-nfse) nem segredo nenhum: a configuração chega
# por variáveis de ambiente do job, e os segredos pelo Key Vault.
#
# Construída no próprio Azure, sem Docker local:  az acr build --registry acrinformenfse --image nfse-robo:teste .
FROM python:3.12-slim

# TZ: o estado do robô no banco (regra de 1 hora do ADN) sempre foi gravado no horário de Brasília
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUTF8=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Sao_Paulo \
    NFSE_RAIZ=/app

RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 robo

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[azure]"

# ENTRYPOINT: argumentos extras do job (--forcar, por exemplo) vão direto para o nfse-robo
USER robo
ENTRYPOINT ["nfse-robo"]
