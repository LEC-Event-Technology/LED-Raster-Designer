// OAuthStore over D1 (the tables in migrations/0001_init.sql).

import type { CodeRecord, GrantRecord, OAuthStore } from "./oauth";

export class D1OAuthStore implements OAuthStore {
	constructor(private db: D1Database) {}

	async putCode(hash: string, r: CodeRecord) {
		const t = Math.floor(Date.now() / 1000);
		await this.db.batch([
			this.db.prepare("DELETE FROM oauth_codes WHERE expires_at < ?").bind(t),
			this.db
				.prepare(
					"INSERT INTO oauth_codes (code_hash, client_id, redirect_uri, code_challenge, email, resource, scope, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
				)
				.bind(hash, r.client_id, r.redirect_uri, r.code_challenge, r.email, r.resource, r.scope, r.expires_at),
		]);
	}

	async takeCode(hash: string) {
		return (await this.db.prepare("DELETE FROM oauth_codes WHERE code_hash = ? RETURNING *").bind(hash).first<CodeRecord>()) ?? null;
	}

	async putRefresh(hash: string, r: GrantRecord) {
		const t = Math.floor(Date.now() / 1000);
		await this.db.batch([
			this.db.prepare("DELETE FROM oauth_refresh WHERE expires_at < ?").bind(t),
			this.db
				.prepare("INSERT INTO oauth_refresh (token_hash, client_id, email, resource, scope, expires_at) VALUES (?, ?, ?, ?, ?, ?)")
				.bind(hash, r.client_id, r.email, r.resource, r.scope, r.expires_at),
		]);
	}

	async takeRefresh(hash: string) {
		return (await this.db.prepare("DELETE FROM oauth_refresh WHERE token_hash = ? RETURNING *").bind(hash).first<GrantRecord>()) ?? null;
	}

	async useJti(iss: string, jti: string, expiresAt: number) {
		const t = Math.floor(Date.now() / 1000);
		const [, inserted] = await this.db.batch([
			this.db.prepare("DELETE FROM oauth_jti WHERE expires_at < ?").bind(t),
			this.db.prepare("INSERT OR IGNORE INTO oauth_jti (iss, jti, expires_at) VALUES (?, ?, ?)").bind(iss, jti, expiresAt),
		]);
		return (inserted.meta?.changes ?? 0) === 1;
	}
}
