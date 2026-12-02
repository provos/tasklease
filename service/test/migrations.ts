export function dropPollerRenewalColumn(sql: SqlStorage): void {
  sql.exec(`DROP INDEX pollers_renewed;
    ALTER TABLE pollers DROP COLUMN last_renewed_at;`);
}

export function dropCompletionLatencyColumns(sql: SqlStorage): void {
  dropPollerRenewalColumn(sql);
  sql.exec(`ALTER TABLE tasks DROP COLUMN first_owned_at;
    ALTER TABLE stats_hourly DROP COLUMN completion_wait_ms_sum;
    ALTER TABLE stats_hourly DROP COLUMN completion_after_claim_ms_sum;
    ALTER TABLE stats_hourly DROP COLUMN completion_count;`);
}
