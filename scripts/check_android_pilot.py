"""Public Android association/release checks; never authenticates a guard."""
import argparse
import json
from urllib.request import urlopen

PACKAGE = "com.synappssys.axs"
FINGERPRINT = "D7:05:0A:E0:3E:DD:28:63:A2:FD:48:91:1A:FE:6E:46:82:45:AC:6E:4E:8A:7C:66:21:CB:9D:25:7F:48:E1:D1"
ORIGINS = ("https://axs-services-frontend-production.up.railway.app", "https://app.axs-mx.com")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if not args.live:
        print("Use --live after both frontend deployments to check public associations")
        return
    for origin in ORIGINS:
        with urlopen(origin + "/.well-known/assetlinks.json", timeout=20) as response:
            if response.status != 200 or "json" not in response.headers.get("Content-Type", ""):
                raise RuntimeError("Public Digital Asset Links response required")
            rows = json.load(response)
        assert any(row.get("target", {}).get("package_name") == PACKAGE
            and FINGERPRINT in row["target"].get("sha256_cert_fingerprints", [])
            and "delegate_permission/common.handle_all_urls" in row.get("relation", []) for row in rows), origin
        print("ANDROID_ASSOCIATION PASS " + origin)


if __name__ == "__main__":
    main()
