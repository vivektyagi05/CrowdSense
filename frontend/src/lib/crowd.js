/**
 * Crowd-intelligence contract (frontend side, Phase 6).
 *
 * The backend returns, per journey, `crowd: { status: 'NOT_AVAILABLE'|'PARTIAL'|'AVAILABLE', label, highest_category, kinds, synthetic }`
 * and, per bus leg (detail), `crowd.segments[]` with one directed stop pair each:
 *   kind: 'observed' | 'reconstructed' | 'historical' | 'predicted' | 'unavailable'
 * The UI never computes occupancy and never upgrades a kind: a historical profile is shown as historical, always.
 * There is no 'live' state anywhere: no live passenger data exists.
 */
export const CROWD_UNAVAILABLE_TITLE = 'Historical crowd data unavailable.';
export const CROWD_UNAVAILABLE_DETAIL = 'ETM passenger data not connected.';

/** Level -> label, colour and a text glyph (colour is never the only carrier of meaning). */
export const CROWD_LEVELS = {
  low: { label: 'Low', color: '#1a7f37', glyph: '●○○○' },
  moderate: { label: 'Moderate', color: '#b7791f', glyph: '●●○○' },
  high: { label: 'High', color: '#c2410c', glyph: '●●●○' },
  very_high: { label: 'Very high', color: '#9b1c1c', glyph: '●●●●' },
};
export const CROWD_NO_DATA_COLOR = '#9aa3ad';

export const KIND_LABEL = {
  observed: 'Observed', reconstructed: 'Reconstructed from boardings and alightings', historical: 'Historical average',
  predicted: 'Predicted (historical-median baseline)', unavailable: 'No data',
};
export const KIND_SHORT = { observed: 'Observed', reconstructed: 'Reconstructed', historical: 'Historical', predicted: 'Predicted', unavailable: 'No data' };

export const levelOf = (category) => CROWD_LEVELS[category] ?? null;

/** Presentation state for a journey's crowd field. Unknown statuses are reported as unknown, never guessed. */
export function describeCrowd(crowd) {
  if (!crowd || crowd.status === 'NOT_AVAILABLE') {
    return { available: false, title: CROWD_UNAVAILABLE_TITLE, detail: crowd?.reason && crowd.reason !== CROWD_UNAVAILABLE_DETAIL ? crowd.reason : CROWD_UNAVAILABLE_DETAIL };
  }
  if (crowd.status === 'AVAILABLE' || crowd.status === 'PARTIAL') {
    const level = levelOf(crowd.highest_category);
    const kinds = (crowd.kinds ?? []).map((k) => KIND_SHORT[k] ?? k);
    return {
      available: true, partial: crowd.status === 'PARTIAL', synthetic: Boolean(crowd.synthetic), level,
      title: level ? `Crowd: ${level.label}` : 'Passenger counts available',
      detail: [kinds.join(' + '), crowd.status === 'PARTIAL' ? `${crowd.segments_available} of ${crowd.segments_total} segments have data` : null].filter(Boolean).join(' · '),
    };
  }
  return { available: false, title: 'Crowd status not recognised.', detail: 'This version of the app cannot display that crowd status.' };
}

/** One directed segment of a leg, ready for display. */
export function describeSegment(seg) {
  if (!seg || seg.kind === 'unavailable') return { available: false, title: 'No crowd data', detail: seg?.reason ?? CROWD_UNAVAILABLE_DETAIL, color: CROWD_NO_DATA_COLOR };
  const level = levelOf(seg.category);
  const bits = [KIND_SHORT[seg.kind] ?? seg.kind];
  if (seg.sample_count != null) bits.push(`${seg.sample_count} trips`);
  if (seg.profile_status === 'stale') bits.push('may be out of date');
  return {
    available: true, level, color: level?.color ?? CROWD_NO_DATA_COLOR, kind: seg.kind,
    title: level ? level.label : `~${Math.round(seg.median_load)} passengers`, detail: bits.join(' · '), explanation: seg.explanation ?? null,
    synthetic: seg.data_origin === 'synthetic_test',
  };
}
