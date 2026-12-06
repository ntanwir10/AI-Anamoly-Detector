"""Prepare an isolated copy and one-day credentials for the qualification drill."""

from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile


root = Path(__file__).resolve().parents[2]
stage = Path(tempfile.mkdtemp(prefix="anomaly-plan-qa."))
ignore = shutil.ignore_patterns(
    "node_modules", "build", "dist", "__pycache__", ".pytest_cache", ".DS_Store", ".env", "tls", ".venv"
)
for service in ("deployments", "data-collector", "aggregator", "ai-service", "dashboard-bff",
                "dashboard-ui", "real-data-collector"):
    shutil.copytree(root / service, stage / service, ignore=ignore)

fixture = stage / "fixture"
fixture.mkdir(mode=0o700)
config = fixture / "openssl.cnf"
config.write_text(
    "[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=extensions\n"
    "[dn]\nCN=localhost\n[extensions]\n"
    "subjectAltName=IP:127.0.0.1,DNS:localhost,DNS:traffic-fixture\n"
    "basicConstraints=critical,CA:TRUE\n"
)
subprocess.run(
    ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
     "-config", str(config), "-keyout", str(fixture / "privkey.pem"),
     "-out", str(fixture / "fullchain.pem")],
    check=True, capture_output=True,
)
(fixture / "fullchain.pem").chmod(0o644)

password = secrets.token_urlsafe(24)
password_hash = subprocess.check_output(
    ["openssl", "passwd", "-apr1", "-stdin"], input=password + "\n", text=True,
).strip()
(fixture / "password").write_text(password)
(fixture / "password").chmod(0o600)
(fixture / "htpasswd").write_text(f"qa:{password_hash}\n")
(fixture / "htpasswd").chmod(0o644)
for name in ("sdk-api-key", "prometheus-token"):
    (fixture / name).write_text(secrets.token_urlsafe(32) + "\n")
    (fixture / name).chmod(0o644)
(fixture / "mode").write_text("idle\n")

(stage / "fixture.env").write_text("\n".join((
    "HTTPS_PORT=18443", "HTTPS_BIND_ADDRESS=127.0.0.1", f"QUALIFICATION_FILES={fixture}",
    f"TLS_CERT_PATH={fixture / 'fullchain.pem'}", f"TLS_KEY_PATH={fixture / 'privkey.pem'}",
    f"DASHBOARD_AUTH_PATH={fixture / 'htpasswd'}", f"SDK_API_KEY_PATH={fixture / 'sdk-api-key'}",
)) + "\n")
print(stage)
