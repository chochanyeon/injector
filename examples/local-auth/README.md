# Local gateway and session contracts

English · [한국어](README.ko.md) · [Injector](../../README.md)

This loopback-only example uses synthetic identities. The Python gateway and platform are reference processes and the session store is real Redis on Podman. The object bootstrap fixture answers one local GET. The identity fixture models the browser redirect. These checks cover routing and session behavior. Production credentials, identity-provider exchanges, object signing, and production role definitions are outside their scope.

## Reproduce

Use Injector's Python environment, a running Podman machine and free loopback ports 19851–19853. Run from the repository root. The report directory must be new.

```text
python injector.py registry-tools scaffold examples/local-auth/fixtures.json --project examples/local-auth
python injector.py sandbox check --registry examples/local-auth/registry.json --target gateway --profile upstream
python injector.py verify-matrix examples/local-auth/matrix.json --registry examples/local-auth/registry.json --project examples/local-auth --output .local/auth-review-01
```

Preview lists missing fixtures. Execution creates only missing files. The manifest pairs `session.ips` with `session.variables.json` under `.injector-local/redis`. The demo assumes one loopback host and an empty JSON object. The registry supplies the port. Copy both entries for each cluster and replace samples with reviewed application formats. Keep user-specific values outside version control.

Read `report.json`. Each case receives a fresh session. Require PASS, intact verification evidence and successful cleanup for every case. RESET applies to the matrix-created sessions. For a single diagnostic session run the following command, poll status until ready, then submit an approved file with sandbox verify.

```text
python injector.py sandbox start --registry examples/local-auth/registry.json --target gateway --profile upstream --wait-ms 20000
python injector.py sandbox verify --session <session-id> --scenario examples/local-auth/approved/session-kr.json --wait-ms 20000
python injector.py sandbox stop --session <session-id>
```

## Reviewed scope

The [matrix](matrix.json) lists the eight reviewed HTTP v3 fixtures in [approved](approved). For MCP, pass each reviewed path as a separate `--scenario` on `sandbox mcp`. Pass the same path to `sandbox_verify`. The directory name alone grants no approval. Review the scenarios again before registering them against another app.

| Cases | Required evidence |
| --- | --- |
| hello, hello_ops | Public route, HTTP 200 and exact response path |
| protected, oidc | A single 302 Location equal to /login, then /oidc/authorize and a synthetic provider response |
| routes | Five registered routes, login and session filters, local region |
| unknown-market | Unknown market rejected with 400 |
| session-kr, session-tw | Local platform login, distinct synthetic roles and a separate gateway lookup in Redis |

The local profile selects a lightweight identity fixture. The upstream profile selects the independent platform process with Redis access. The matrix uses this same selection through platform=upstream for login. The platform creates a 60-second session marker. A replay binding passes the live ID into the gateway lookup. Only the selected fields enter evidence. A missing or duplicate Location fails the check. The verifier never follows redirects and records the reviewed local path only on an exact match.

## Adapting an existing registry

1. Find the real application configuration keys. Use a local variant, endpoint injections and a profile selection per dependency. Select a reviewed mock or start the actual local upstream. Map AUTH_BASE_URL to the app's supported auth configuration. Source REDIS_HOST and REDIS_PORT from the registry endpoint. Review template paths against the consuming checkout.
2. Use documented local Spring properties, a local object endpoint and a dedicated no-op provider. Map the application's stage, region, active profiles, refresh switch and config source explicitly. The sample uses environment keys. A JVM application may consume Spring properties or system properties instead. A registration needs an app-supported hook for each option. Keep the upstream's own settings aligned as well.
3. In registry 1.1 `localPolicy.envEquals` compares resolved non-secret settings exactly. `loopbackEndpoints` accepts literal loopback IPs and HTTP(S) URLs with numeric loopback hosts. A mismatched or missing key blocks resolution and reports the key only. This preflight covers declared environment keys. The application must also check effective settings when other sources have higher priority. Keep policies on local variants. Production network isolation requires host controls.
