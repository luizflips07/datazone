#!/bin/bash
# Baixa as ferramentas no container do CodeBuild, conferindo o checksum.
# Uso: bash pipeline/instalar.sh terraform [conftest]
set -euo pipefail
cd /tmp

for tool in "$@"; do
  case "$tool" in
    terraform)
      file="terraform_${TERRAFORM_VERSION}_linux_amd64.zip"
      url="https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}"
      curl -sSfLO "$url/$file"
      curl -sSfL "$url/terraform_${TERRAFORM_VERSION}_SHA256SUMS" | grep " $file\$" | sha256sum -c -
      unzip -oq "$file" terraform -d /usr/local/bin
      ;;
    conftest)
      file="conftest_${CONFTEST_VERSION}_Linux_x86_64.tar.gz"
      url="https://github.com/open-policy-agent/conftest/releases/download/v${CONFTEST_VERSION}"
      curl -sSfLO "$url/$file"
      curl -sSfL "$url/checksums.txt" | grep " $file\$" | sha256sum -c -
      tar -xzf "$file" -C /usr/local/bin conftest
      ;;
    *)
      echo "ferramenta desconhecida: $tool" >&2
      exit 1
      ;;
  esac
done
