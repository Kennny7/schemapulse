# Kibana Setup for SchemaPulse (v0.1.0)

After starting the ELK profile (`.\scripts\start-full.ps1`), open `http://localhost:25601`:

1. Go to **Stack Management -> Data Views -> Create data view**.
2. Set **Name** to `SchemaPulse Logs`.
3. Set **Index pattern** to `schemapulse-logs-*`.
4. Set **Timestamp field** to `@timestamp`.
5. Open **Analytics -> Discover** and filter with KQL examples:
   - LLM auto-adaptation changes: `event : "llm.adapted"`
   - Blocked SQL sandbox queries: `event : "sandbox.blocked"`
   - Multi-tenant RLS changes: `event : "tenant.policy_applied"`
   - Zero-downtime migrations: `event : "migration.*"`
   - Index/pgvector tuning: `event : "tuning.*"`
