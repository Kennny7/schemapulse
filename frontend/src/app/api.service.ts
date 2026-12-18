import { Injectable } from '@angular/core';
import { HttpClient, HttpHeaders } from '@angular/common/http';
import { Observable } from 'rxjs';

export interface UserProfile {
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  tenant_id: string;
}

@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly baseUrl = '/api';
  private token = localStorage.getItem('schemapulse_token') || '';

  constructor(private readonly http: HttpClient) {}

  setToken(token: string): void {
    this.token = token;
    if (token) {
      localStorage.setItem('schemapulse_token', token);
    } else {
      localStorage.removeItem('schemapulse_token');
    }
  }

  getToken(): string {
    return this.token;
  }

  private headers(): HttpHeaders {
    return this.token
      ? new HttpHeaders({ Authorization: `Bearer ${this.token}` })
      : new HttpHeaders();
  }

  getReady(): Observable<any> {
    return this.http.get(`${this.baseUrl}/ready`);
  }

  getPresets(): Observable<any> {
    return this.http.get(`${this.baseUrl}/demo/presets`);
  }

  login(email: string, password: string): Observable<any> {
    return this.http.post(`${this.baseUrl}/auth/login`, { email, password });
  }

  me(): Observable<any> {
    return this.http.get(`${this.baseUrl}/auth/me`, { headers: this.headers() });
  }

  getCatalog(crypticOnly = false): Observable<any> {
    return this.http.get(`${this.baseUrl}/catalog?cryptic_only=${crypticOnly}`);
  }

  runDiscovery(useLlm = true): Observable<any> {
    return this.http.post(`${this.baseUrl}/catalog/discover?use_llm=${useLlm}`, {}, { headers: this.headers() });
  }

  getSchemaContext(question: string, tenantId: string, topK = 4): Observable<any> {
    return this.http.post(`${this.baseUrl}/schema/context`, { question, tenant_id: tenantId, top_k: topK });
  }

  getTenants(): Observable<any> {
    return this.http.get(`${this.baseUrl}/tenants`);
  }

  applyTenantPolicy(tenant_id: string, tenant_name: string, isolation_mode: string): Observable<any> {
    return this.http.post(
      `${this.baseUrl}/tenants/policy`,
      { tenant_id, tenant_name, isolation_mode },
      { headers: this.headers() }
    );
  }

  verifyIsolation(tenant_a: string, tenant_b: string): Observable<any> {
    return this.http.post(`${this.baseUrl}/tenants/verify-isolation`, { tenant_a, tenant_b });
  }

  getIndexHealth(): Observable<any> {
    return this.http.get(`${this.baseUrl}/health/indexes`);
  }

  tuneIndexes(ef_search: number, ivfflat_probes: number): Observable<any> {
    return this.http.post(
      `${this.baseUrl}/health/tune`,
      { ef_search, ivfflat_probes },
      { headers: this.headers() }
    );
  }

  assessMigration(title: string, target_table: string, ddl_sql: string): Observable<any> {
    return this.http.post(`${this.baseUrl}/migrations/assess`, { title, target_table, ddl_sql });
  }

  executeMigration(title: string, target_table: string, ddl_sql: string, dry_run = false): Observable<any> {
    return this.http.post(
      `${this.baseUrl}/migrations/execute`,
      { title, target_table, ddl_sql, dry_run },
      { headers: this.headers() }
    );
  }

  getMigrationHistory(): Observable<any> {
    return this.http.get(`${this.baseUrl}/migrations/history`);
  }

  runSandbox(sql: string, tenant_id: string, limit = 100, explain_only = false): Observable<any> {
    return this.http.post(`${this.baseUrl}/sandbox/query`, { sql, tenant_id, limit, explain_only });
  }

  getSandboxAuditLogs(): Observable<any> {
    return this.http.get(`${this.baseUrl}/sandbox/audit-logs`);
  }

  getLlmStatus(): Observable<any> {
    return this.http.get(`${this.baseUrl}/llm/status`);
  }

  probeLlm(): Observable<any> {
    return this.http.post(`${this.baseUrl}/llm/probe`, {}, { headers: this.headers() });
  }

  configureLlm(payload: any): Observable<any> {
    return this.http.post(`${this.baseUrl}/llm/configure`, payload, { headers: this.headers() });
  }

  getLogs(eventPrefix = ''): Observable<any> {
    const q = eventPrefix ? `?limit=120&event_prefix=${encodeURIComponent(eventPrefix)}` : '?limit=120';
    return this.http.get(`${this.baseUrl}/logs${q}`);
  }
}
