const NON_QUANTIFIED_SAVINGS = [
  "not quantified",
  "cannot be quantified",
  "not available",
  "unavailable",
  "unknown",
  "no confirmed savings",
];

export function hasQuantifiedSavings(value: string | null | undefined): value is string {
  const normalized = value?.trim().toLowerCase();
  return Boolean(
    normalized &&
      !NON_QUANTIFIED_SAVINGS.some((placeholder) => normalized.includes(placeholder)) &&
      /\d/.test(normalized),
  );
}
