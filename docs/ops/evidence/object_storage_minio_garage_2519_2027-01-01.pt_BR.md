# Prova local object storage: MinIO e Garage (issue #2519)

**Data:** 2027-01-01. Somente dados sintéticos. Evidência do que foi executado, **não** conclusão jurídica.

| Campo | MinIO | Garage |
| ----- | ----- | ------ |
| Versão | `2025-05-24T17-08-30Z` (edição comunitária, AGPL-3.0) | `v2.1.0` |
| Imagem | `docker.io/bitnamilegacy/minio` | `docker.io/dxflrs/garage` |
| Digest | `sha256:451fe6858cb770cc9d0e77ba811ce287420f781c7c1b806a386f6896471a349c` | `sha256:850490b7aef237f30859c7deeae8a7c99121cccbdf13dc57d6d10ae6e3e3694d` |

O projeto MinIO foi arquivado e não distribui mais imagens nem binários. Esta é a última compilação pública encontrada que não exige conta; ela não recebe correções de segurança, então use só para teste. O AIStor, produto atual do fornecedor, **não** foi testado.

**Resultados:** nos dois servidores, a varredura por HTTP (com as duas flags) e por HTTPS (com CA local), em `path` e `virtual`, leu todos os objetos e achou todos os dados sintéticos. No MinIO, 2303 de 2303 objetos em várias páginas. As recusas foram confirmadas: `http://` sem as flags, endereço público, endereço de metadados e loopback sem `allow_private_networks`. Credencial errada, bucket inexistente e falta de permissão registram o motivo em `scan_failures`. O segredo não apareceu nos logs nem no SQLite.

**Diferenças:** com o segredo errado, o MinIO gera `auth_failed` e o Garage gera `permission_denied`. Com a `region` errada, este MinIO aceita e o Garage recusa.

**Defeitos achados e corrigidos:** objeto gravado com `Content-Encoding: gzip` nunca era lido; um único objeto com essa marca e outro conteúdo encerrava o alvo inteiro; e um objeto com codificação desconhecida podia ser varrido comprimido e contado como lido. Agora `gzip` e `deflate` são descompactados, e o que não puder ser lido por inteiro vira `extract_failed` só daquele objeto.

**Não provado:** AIStor, Cloudflare R2, servidores distribuídos, token de sessão, limitação de taxa, objetos grandes ou multipart, performance.

Tabela completa: [object_storage_minio_garage_2519_2027-01-01.md](object_storage_minio_garage_2519_2027-01-01.md).
