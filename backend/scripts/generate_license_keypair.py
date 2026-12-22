"""
產生桌面授權用的 Ed25519 金鑰對。

用法（在 backend/ 目錄下）::

    uv run python scripts/generate_license_keypair.py

輸出：
- LICENSE_SIGNING_KEY：私鑰（raw 32 bytes 的 base64）。只設定在網站伺服器的
  環境變數中（例如 Coolify），不可提交到 git，也不可放進桌面安裝檔。
- LICENSE_PUBLIC_KEY：公鑰（raw 32 bytes 的 base64）。內嵌在桌面版中用來驗簽；
  網站也會由 GET /api/license/public-key 提供同一把公鑰。

更換金鑰會讓所有已發出的授權無法再驗證與續期，所有裝置都必須重新登入啟用。
"""

import base64
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def main() -> int:
    key = Ed25519PrivateKey.generate()
    private_raw = key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_raw = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    print(f"LICENSE_SIGNING_KEY={base64.b64encode(private_raw).decode('ascii')}")
    print(f"LICENSE_PUBLIC_KEY={base64.b64encode(public_raw).decode('ascii')}")
    print(
        "\n# 私鑰只設定在網站伺服器的環境變數，不要提交到 git。",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
