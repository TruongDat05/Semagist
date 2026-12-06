import { adminRequest, buildQueryString } from './admin-api.ts';

export interface MetricBucket {
  label: string; provider?: string; requests: number; tokens: number; cost_usd: number | null;
  known_cost_requests: number; unknown_cost_requests: number; failed: number;
  token_parts: Record<string, number>;
}
export interface AccountActivitySummary {
  account_id:string;name:string;email:string;verified:boolean;is_active:boolean;
  last_active_at:number;questions:number;notes:number;highlights:number;
  requests:number;tokens:number;cost_usd:number|null;unknown_cost_requests:number;
}
export interface InsightReport {
  accounts:AccountActivitySummary[];
  cost_reference: {version:string;formula:string;rates:Array<{model:string;input_rate:string;cached_rate:string|null;output_rate:string;effective_from:string;source:string}>};
  definition_version: string; definitions: Record<string, string>; limitations: string[];
  generated_at: string; collection_started_at: string; cache_seconds: number;
  period: { range: string; date_from: string; date_to: string; timezone: string; utc_from: string; utc_to_exclusive: string };
  catalog: { active: string[]; archived: string[]; providers:string[];operations:string[]; roles: Record<string,string> };
  users: { lifetime_registered: number; retained_accounts: number; verified_users: number; new_users: number;
    lifetime_active: number; selected_active: number; registration_channels: Record<string,number>;
    growth: Array<{date:string;new_users:number;cumulative_users:number;active_users:number}> };
  live: { dau:number;wau:number;mau:number;online_users:number;observed_at:string };
  usage: Omit<MetricBucket,'label'> & {success_rate_pct:number|null;avg_latency_ms:number|null;p50_latency_ms:number|null;
    p95_latency_ms:number|null;p99_latency_ms:number|null;ttft_ms:number|null;latency_samples:number;
    estimated_usage_requests:number;unverified_token_semantics_requests:number;model_identity_mismatches:number;cache_efficiency_pct:number|null};
  finance: { estimated_api_cost_usd:number|null;estimated_reference_cost_usd:number|null;historical_snapshot_cost_usd:number;
    stored_unverified_cost_usd:number;provider_confirmed_cost_usd:number|null;invoiced_cost_usd:number|null;
    recognized_revenue_usd:number|null;contribution_profit_usd:number|null;known_cost_requests:number;unknown_cost_requests:number;
    nominal_service_charges_usd:number;cash_collected_vnd:number;gross_cash_collected_vnd:number;cash_refunded_vnd:number;paid_customers:number;credits_consumed:number;
    paid_credits_consumed:number;promotional_credits_consumed:number;unknown_source_credits:number;uncertain_attempts:number;uncertain_cost_exposure_usd:number;configured_markup:number;
    effective_markup:number|null;effective_markup_charged_only:number|null;matched_api_cost_usd:number;
    matched_nominal_charges_usd:number;nominal_inference_spread_usd:number|null;settled_attempts:number;zero_charge_attempts:number;
    uncollected_credits:number;nominal_charge_reconciliation_gap_credits:number;usd_to_vnd_rate:number;scope:string;discrepancies:string[] };
  dimensions: Record<'model'|'provider'|'operation'|'user'|'plan',MetricBucket[]>;
  series: Array<Omit<MetricBucket,'label'> & {date:string;questions:number;conversations:number;active_users:number}>;
  research: {questions:number;agent_runs:number;conversations:number;undated_conversations:number;unique_papers:number;paper_views:number|null;
    highlights:number;notes:number;notebooks:number;scope:string};
  engagement: {features:Array<{label:string;events:number;users:number;adoption_pct:number|null}>;cohorts:Array<{week:string;users:number;d1_pct:number|null;d7_pct:number|null;d30_pct:number|null;
    d1_eligible:number;d7_eligible:number;d30_eligible:number}>;returning_users:number;
    activation_funnel:Array<{label:string;value:number}>;heatmap:Array<{weekday:number;hour:number;questions:number}>};
  feedback: {likes:number;dislikes:number;unique_voters:number;approval_pct:number|null;coverage_pct:number|null;
    eligible_answers:number;covered_answers:number;daily:Array<{date:string;likes:number;dislikes:number}>;
    by_model:Array<{label:string;likes:number;dislikes:number;approval_pct:number|null}>};
}
export interface RecordsReport {
  definitions:Record<string,string>;definition_version:string;limitations:string[];
  records:Record<string, {value?:number;observed_at?:string;[key:string]:unknown}|null>;
  milestones:Array<{metric:string;threshold:number;achieved_at:string;definition_version:string;completeness:string}>;
  snapshots:Array<{period_kind:string;period_start:string;definition_version:string;observed_at:string;
    metrics:Record<string,number|null>;completeness:Record<string,unknown>}>;
  total_snapshots:number;limit:number;offset:number;
}
export interface InsightFilters { range:string;date_from?:string;date_to?:string;timezone:string;
  model?:string;provider?:string;operation?:string;owner_id?:string }
export function fetchInsights(token:string, filters:InsightFilters, signal:AbortSignal, refresh=false) {
  return adminRequest<InsightReport>(`/insights${buildQueryString({...filters,refresh:refresh?'true':undefined})}`,token,{signal});
}
export function fetchRecords(token:string,signal:AbortSignal,offset=0) {
  return adminRequest<RecordsReport>(`/records?limit=50&offset=${offset}`,token,{signal});
}
