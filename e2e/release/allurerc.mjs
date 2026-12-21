/**
 * Allure Report 3 for the release scenarios (ADR 0147 point 4): one site per run from the
 * scrubbed results, with the trend of earlier runs read from and appended to one history file.
 * On the test cluster both live on the reports volume (RELEASE_REPORT_DIR, the Job sets it);
 * locally they stay under release/.
 *
 * A plain object, not `defineConfig` from `allure`: that package's entry point is the command
 * line itself, and importing it here would run it (scrub.mjs reads `output` from this file).
 */

const reports = process.env.RELEASE_REPORT_DIR ?? 'release';

/** @type {import('allure').AllureConfig} */
export default {
  name: 'OpenPlanner release scenarios',
  output: process.env.RELEASE_SITE_DIR ?? `${reports}/allure-report`,
  historyPath: `${reports}/history.jsonl`,
  // A year of daily runs; older runs drop out of the trend.
  historyLimit: 400,
  plugins: {
    awesome: {
      options: {
        reportName: 'OpenPlanner release scenarios',
        singleFile: false,
        reportLanguage: 'en',
        groupBy: ['epic', 'feature', 'story'],
      },
    },
  },
};
