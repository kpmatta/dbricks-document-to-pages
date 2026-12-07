import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

with patch.dict(
    os.environ,
    {"PDF_TO_GENIE_LOCAL_OAUTH": "0", "PDF_TO_GENIE_BOOT_SELFTEST": "0"},
):
    import app


class AuthenticationTests(unittest.TestCase):
    def test_dotenv_loads_for_local_entrypoint_but_not_wsgi_import(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script_path = root / "app.py"
            shutil.copyfile(Path(app.__file__), script_path)
            (root / ".env").write_text(
                "PDF_TO_GENIE_LOCAL_OAUTH=1\nDATABRICKS_CONFIG_PROFILE=local-test\n"
            )
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith("DATABRICKS_") and not key.startswith("PDF_TO_GENIE_")
            }
            script = """
import runpy
import sys
import os
from unittest.mock import Mock, patch
config = Mock(host="https://workspace.example")
with patch("databricks.sdk.config.Config", return_value=config) as constructor, \\
     patch("flask.Flask.run") as run:
    result = runpy.run_path(sys.argv[1], run_name="__main__")
assert result["LOCAL_OAUTH"]
constructor.assert_called_once_with(profile=os.environ["DATABRICKS_CONFIG_PROFILE"], auth_type="databricks-cli")
run.assert_called_once_with(host="127.0.0.1", port=8000)
"""
            local = subprocess.run(
                [sys.executable, "-c", script, str(script_path)],
                env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(local.returncode, 0, local.stderr)

            env["DATABRICKS_CONFIG_PROFILE"] = "shell-profile"
            overridden = subprocess.run(
                [sys.executable, "-c", script, str(script_path)],
                env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(overridden.returncode, 0, overridden.stderr)

            hosted_script = """
import runpy
import sys
from unittest.mock import patch
with patch("databricks.sdk.config.Config") as constructor:
    result = runpy.run_path(sys.argv[1], run_name="app")
assert not result["LOCAL_OAUTH"]
constructor.assert_not_called()
"""
            env["DATABRICKS_APP_URL"] = "https://app.example"
            hosted = subprocess.run(
                [sys.executable, "-c", hosted_script, str(script_path)],
                env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(hosted.returncode, 0, hosted.stderr)

    def test_databricks_gunicorn_startup_serves_app_on_configured_port(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("DATABRICKS_") and not key.startswith("PDF_TO_GENIE_")
        }
        env.update(DATABRICKS_APP_PORT=str(port), DATABRICKS_APP_URL="https://app.example")
        process = subprocess.Popen(
            [sys.executable, "-m", "gunicorn", "--config", "gunicorn.conf.py", "app:app"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            url = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + 10
            while True:
                try:
                    with urlopen(url, timeout=1) as response:
                        self.assertEqual(response.status, 200)
                        self.assertIn(b"dbricks-document-to-pages", response.read())
                    break
                except URLError:
                    if process.poll() is not None or time.monotonic() >= deadline:
                        self.fail("Gunicorn did not start")
                    time.sleep(0.1)
            with self.assertRaises(HTTPError) as error:
                urlopen(f"{url}/api/browse?path=/Volumes/a/b/c", timeout=2)
            self.assertEqual(error.exception.code, 401)
        finally:
            process.terminate()
            process.wait(timeout=10)

    def test_cli_profile_supplies_host_and_token_to_browse_endpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cli = root / "databricks"
            cli.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then\n"
                "  echo 'Databricks CLI v1.12.1'\n"
                "else\n"
                "  echo '{\"token_type\":\"Bearer\",\"access_token\":\"test-token\","
                "\"expiry\":\"2099-01-01T00:00:00Z\"}'\n"
                "fi\n"
            )
            cli.chmod(0o755)
            config = root / "databrickscfg"
            config.write_text("[local-test]\nhost = https://workspace.example\n")
            env = {key: value for key, value in os.environ.items() if not key.startswith("DATABRICKS_")}
            env.update(
                PATH=f"{root}{os.pathsep}{os.environ.get('PATH', '')}",
                DATABRICKS_CONFIG_FILE=str(config),
                DATABRICKS_CONFIG_PROFILE="local-test",
                PDF_TO_GENIE_LOCAL_OAUTH="1",
            )
            script = """
from unittest.mock import Mock, patch
metadata = Mock(account_id=None, workspace_id=None, oidc_endpoint=None, cloud=None,
                token_federation_default_oidc_audiences=[])
with patch("databricks.sdk.config.get_host_metadata", return_value=metadata):
    import app
response = Mock(status_code=200)
response.json.return_value = {"contents": []}
with patch.object(app.requests, "request", return_value=response) as request:
    result = app.app.test_client().get("/api/browse?path=/Volumes/a/b/c")
assert result.status_code == 200
assert request.call_args.args[1] == "https://workspace.example/api/2.0/fs/directories/Volumes/a/b/c"
assert request.call_args.kwargs["headers"]["Authorization"] == "Bearer test-token"
"""
            try:
                result = subprocess.run(
                    [sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=10
                )
            except subprocess.TimeoutExpired as exc:
                self.fail(f"CLI profile test timed out: {exc.stderr!r}")
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_local_oauth_uses_fresh_sdk_headers_without_service_principal(self):
        config = Mock()
        config.authenticate.side_effect = [
            {"Authorization": "Bearer first-token"},
            {"Authorization": "Bearer refreshed-token"},
        ]
        with (
            patch.object(app, "LOCAL_CONFIG", config),
            patch.object(app, "call_api", side_effect=["first", "second"]) as call_api,
            patch.object(app, "sp_token") as sp_token,
            patch.object(app, "user_token") as user_token,
        ):
            self.assertEqual(app.call_api_any("GET", "/one"), "first")
            self.assertEqual(app.call_api_any("GET", "/two"), "second")

        self.assertEqual(call_api.call_args_list[0].args, ("GET", "/one", "first-token"))
        self.assertEqual(call_api.call_args_list[1].args, ("GET", "/two", "refreshed-token"))
        sp_token.assert_not_called()
        user_token.assert_not_called()

    def test_local_oauth_failure_does_not_fall_back_to_service_principal(self):
        config = Mock()
        config.authenticate.side_effect = ValueError("expired")
        with (
            patch.object(app, "LOCAL_CONFIG", config),
            patch.object(app, "sp_token") as sp_token,
            self.assertRaises(app.ApiError) as error,
        ):
            app.call_api_any("GET", "/test")
        self.assertEqual(error.exception.status, 401)
        sp_token.assert_not_called()

    def test_deployed_user_token_falls_back_to_service_principal_on_403(self):
        with (
            patch.object(app, "LOCAL_CONFIG", None),
            patch.object(app, "user_token", return_value="user-token"),
            patch.object(app, "sp_token", return_value="sp-token"),
            patch.object(
                app, "call_api", side_effect=[app.ApiError(403, "denied"), "success"]
            ) as call_api,
        ):
            self.assertEqual(app.call_api_any("GET", "/test"), "success")
        self.assertEqual([call.args[2] for call in call_api.call_args_list], ["user-token", "sp-token"])

    def test_page_url_uses_workspace_for_local_mode(self):
        with patch.object(app, "HOST", "https://workspace.example"), patch.object(
            app, "LOCAL_CONFIG", Mock()
        ):
            self.assertEqual(app.page_url("123"), "https://workspace.example/discover/pages/123")
            self.assertEqual(app.page_url(""), "")
        with patch.object(app, "LOCAL_CONFIG", None):
            self.assertEqual(app.page_url("123"), "/discover/pages/123")


if __name__ == "__main__":
    unittest.main()
