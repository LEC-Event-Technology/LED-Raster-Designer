// The Workers runtime's own rule about fetch, which Node's fetch does not
// share: "error" is not a redirect mode there, and asking for it throws.
export function workersInit(init?: RequestInit) {
	if (init?.redirect !== undefined && !["follow", "manual"].includes(init.redirect)) {
		throw new TypeError('Invalid redirect value. Use "follow" or "manual".');
	}
}
