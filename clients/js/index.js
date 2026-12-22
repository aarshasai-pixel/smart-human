// @arthvit/smart-human-client: the two exports agent-platform uses (src/clients/tool-packages.ts).
import createClient from 'openapi-fetch';
import { apiSpec } from './spec.js';

export { apiSpec };

export function createApiClient({ baseUrl, fetch } = {}) {
  return createClient({ baseUrl, fetch });
}
