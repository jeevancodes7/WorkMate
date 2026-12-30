/**
 * Single source of truth for configuration.
 * Never read import.meta.env anywhere else — and never type a URL
 * into a component. Vite inlines these at BUILD time, so the values
 * present during `npm run build` are the values that ship.
 */

function bool(value: string | undefined, fallback = false): boolean {
  if (value === undefined) return fallback;
  return value === 'true' || value === '1';
}

export const env = {
  apiBaseUrl: import.meta.env.VITE_API_BASE_URL ?? '',

  useMockApi: bool(import.meta.env.VITE_USE_MOCK_API, false),
} as const;