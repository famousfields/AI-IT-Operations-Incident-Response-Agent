// Sample incidents for quick testing of the analysis.

export interface Sample {
  label: string
  service: string
  logs: string
}

export const SAMPLES: Sample[] = [
  {
    label: 'DB pool exhausted',
    service: 'checkout-api',
    logs: `2026-12-17T10:02:09Z INFO  checkout-api Handling POST /orders user=8841
2026-12-17T10:02:10Z WARN  checkout-api db pool: 20/20 connections in use, 37 waiting
2026-12-17T10:02:11Z WARN  checkout-api slow query 8412ms: SELECT * FROM orders WHERE user_id = $1 ORDER BY created_at
2026-12-17T10:02:12Z ERROR checkout-api psycopg.OperationalError: connection pool exhausted (max=20, timeout=5s)
Traceback (most recent call last):
  File "app/orders.py", line 88, in create_order
    with pool.connection() as conn:
  File "psycopg_pool/pool.py", line 301, in connection
    raise PoolTimeout("couldn't get a connection after 5.00 sec")
2026-12-17T10:02:12Z ERROR checkout-api POST /orders 500 (5012ms)
2026-12-17T10:02:14Z ERROR checkout-api POST /orders 500 (5009ms)
2026-12-17T10:02:15Z ERROR checkout-api POST /orders 500 (5011ms)`,
  },
  {
    label: 'OOM killed',
    service: 'report-worker',
    logs: `2026-12-17T03:14:01Z INFO  report-worker Starting job nightly_export rows=48210033
2026-12-17T03:19:44Z INFO  report-worker loaded 31200000 rows into memory (rss=3.7GiB)
2026-12-17T03:21:02Z WARN  report-worker memory usage 97% of container limit (4GiB)
2026-12-17T03:21:09Z FATAL report-worker container killed: OOMKilled (exit code 137)
kubelet: Container report-worker in pod report-worker-7c9d6 was OOMKilled, restarting (restartCount=6)
2026-12-17T03:21:40Z INFO  report-worker Starting job nightly_export rows=48210033`,
  },
  {
    label: 'Expired TLS cert',
    service: 'payments-gateway',
    logs: `2026-12-17T14:00:03Z ERROR payments-gateway upstream call failed: https://api.partner-bank.example/v2/charge
2026-12-17T14:00:03Z ERROR payments-gateway javax.net.ssl.SSLHandshakeException: PKIX path validation failed: java.security.cert.CertPathValidatorException: validity check failed
2026-12-17T14:00:03Z ERROR payments-gateway Caused by: java.security.cert.CertificateExpiredException: NotAfter: Wed Dec 17 13:59:59 UTC 2026
2026-12-17T14:00:04Z ERROR payments-gateway charge failed for order 55120: upstream unavailable
2026-12-17T14:00:09Z ERROR payments-gateway charge failed for order 55121: upstream unavailable
2026-12-17T14:00:15Z WARN  payments-gateway circuit breaker OPEN for partner-bank`,
  },
  {
    label: 'Bad config deploy',
    service: 'auth-service',
    logs: `2026-12-17T09:30:00Z INFO  auth-service deploy v2.14.0 rolled out (config rev 77)
2026-12-17T09:30:02Z ERROR auth-service KeyError: 'JWT_ISSUER'
  File "auth/tokens.py", line 41, in verify_token
    issuer = settings["JWT_ISSUER"]
2026-12-17T09:30:02Z ERROR auth-service GET /me 500
2026-12-17T09:30:03Z ERROR auth-service GET /me 500
2026-12-17T09:30:03Z WARN  auth-service config rev 77 diff: - JWT_ISSUER=https://id.example.com  + JWT_ISSUR=https://id.example.com
2026-12-17T09:30:10Z ERROR auth-service health check failed (3 consecutive)`,
  },
]
