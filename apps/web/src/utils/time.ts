/**
 * Parse timestamps returned by the API as UTC and format them in the browser's
 * local timezone.
 *
 * MySQL DATETIME(6) values historically lacked a trailing `Z` or `+00:00`.
 * Treating timezone-less ISO strings as UTC guarantees consistent local display
 * (e.g., UTC+8 Beijing time) instead of shifting timestamps by the local offset.
 */
export function parseUtcDate(value: string | Date | null | undefined): Date | null {
  if (!value) return null;
  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : value;
  }
  const trimmed = value.trim();
  if (!trimmed) return null;
  const hasTimezone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(trimmed);
  const normalized = hasTimezone
    ? trimmed
    : trimmed.includes("T")
      ? `${trimmed}Z`
      : `${trimmed.replace(" ", "T")}Z`;
  const parsed = new Date(normalized);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function formatDateTime(value: string | Date | null | undefined): string {
  const date = parseUtcDate(value);
  return date ? date.toLocaleString() : "-";
}

export function formatDate(value: string | Date | null | undefined): string {
  const date = parseUtcDate(value);
  return date ? date.toLocaleDateString() : "-";
}

export function formatTime(value: string | Date | null | undefined): string {
  const date = parseUtcDate(value);
  return date ? date.toLocaleTimeString() : "-";
}
