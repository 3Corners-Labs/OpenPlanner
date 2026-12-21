/**
 * What the release scenarios (ADR 0147) read from their environment: the installation under
 * test, the organisation and services of `regressie`, the Mailpit API, the staff accounts and the
 * version under test. On the test cluster the Job sets these from its template and the Secret
 * `release-scenarios` (docs/release-scenarios.md); nothing here has a default that names a real
 * installation, and no password or authenticator secret is ever written anywhere.
 */

/** A required variable; an empty or missing one stops the run with its name (never its value). */
function required(name: string): string {
  const value = process.env[name]?.trim();
  if (!value) throw new Error(`${name} is not set (docs/release-scenarios.md, Running it by hand)`);
  return value;
}

const optional = (name: string, fallback: string): string => process.env[name]?.trim() || fallback;

/**
 * The run's id: one per invocation, set by the config before the workers start so every worker
 * sees the same one (`<UTC date>-<time>`, or RELEASE_RUN_ID as the Job names it).
 */
export function runId(): string {
  const id = process.env.RELEASE_RUN_ID ?? new Date().toISOString().replace(/[-:]/g, '').replace('T', '-').slice(0, 13);
  if (!/^[0-9a-z-]{4,40}$/.test(id)) throw new Error('RELEASE_RUN_ID may hold lower-case letters, digits and hyphens only');
  return id;
}

/** A staff account of the bundled identity provider, with the authenticator's secret when the realm asks for one. */
export type StaffAccount = { username: string; password: string; totp?: string };

function staff(prefix: string): StaffAccount {
  return {
    username: required(`${prefix}_USERNAME`),
    password: required(`${prefix}_PASSWORD`),
    totp: process.env[`${prefix}_TOTP`]?.trim() || undefined,
  };
}

/** The target of this run, read when a test needs it (listing the tests needs none of it). */
export const target = {
  /** The installation's public address, as its emails link to it (PUBLIC_BASE_URL). */
  baseUrl: (): string => required('RELEASE_BASE_URL').replace(/\/$/, ''),
  /** The organisation of the scenarios; never the demo or showcase organisations (ADR 0147 point 1). */
  organisation: (): string => optional('RELEASE_ORG', 'regressie'),
  /** The Mailpit API of the cluster (never published), e.g. http://mailpit.openplanner.svc:8025. */
  mailUrl: (): string => required('RELEASE_MAIL_URL').replace(/\/$/, ''),
  /** The service that A1, A2 and A5 book on (asks for confirmation, as every service does: ADR 0056). */
  bookService: (): string => optional('RELEASE_SERVICE_BOOK', 'afspraak'),
  /** The service with `join_client=embedded` and the trial call on, for V1. */
  videoService: (): string => optional('RELEASE_SERVICE_VIDEO', 'video'),
  /** The planner: a service admin of the `regressie` services, who sees their agenda. */
  planner: (): StaffAccount => staff('RELEASE_PLANNER'),
  /** The booking service's minimum notice in minutes; a chosen time lies 10 minutes past it (helpers.ts). */
  noticeMinutes: (): number => Number(optional('RELEASE_NOTICE_MINUTES', '60')),
};

/**
 * The version under test and its commit. Neither `/api/v1/instance` nor `/readyz` says the
 * version (they answer the installation's id and its health only), so the runner passes the
 * running image's `python -m app.cli version` in (release-scenarios.sh does).
 */
export const versionUnderTest = (): string => optional('RELEASE_VERSION', 'unknown');
export const commitUnderTest = (): string => optional('RELEASE_COMMIT', 'unknown');
