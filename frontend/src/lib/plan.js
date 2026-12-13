// View-model helpers for the Phase 5 journey planner. The backend decides everything (which journeys exist, whether a
// transfer is feasible, how they rank); this file only reshapes the response for display and applies *display* filters.
// Nothing here computes a time, a duration of a journey, a transfer or a ranking.
import { clockOf } from './time.js';

/** URL sort vocabulary (kept compatible with Phase 3 links) -> the backend ranking strategy that implements it. */
export const SORT_STRATEGY = { fastest: 'fastest', arrival: 'earliest_arrival', transfers: 'fewest_transfers', walking: 'least_walking', balanced: 'balanced' };
export const SORT_LABEL = {
  earliest: 'Earliest departure', fastest: 'Fastest', arrival: 'Earliest arrival', transfers: 'Fewest transfers', walking: 'Least walking', balanced: 'Balanced',
};
export const STRATEGY_LABEL = {
  fastest: 'Fastest', earliest_arrival: 'Earliest arrival', fewest_transfers: 'Fewest transfers', least_walking: 'Least walking', balanced: 'Balanced',
};

export const minutes = (seconds) => Math.round((seconds ?? 0) / 60);
export const busLegs = (j) => j.legs.filter((l) => l.type === 'bus');
export const transferLegs = (j) => j.legs.filter((l) => l.type === 'transfer');
export const durationMinutes = (j) => minutes(j.metrics.duration_s);

/** Orderings worth offering for THIS result set: an ordering that cannot change the order is not shown. */
export function availableSorts(journeys) {
  const varies = (f) => new Set(journeys.map(f)).size > 1;
  const transfersVary = varies((j) => j.metrics.transfers);
  const walkingVary = varies((j) => j.metrics.walking_m);
  return Object.entries(SORT_LABEL)
    .filter(([key]) => (key === 'transfers' ? transfersVary : key === 'walking' ? walkingVary : key === 'balanced' ? transfersVary || walkingVary : true))
    .map(([value, label]) => ({ value, label }));
}

/** Every ordering the form may name before any result exists. */
export const ALL_SORTS = Object.entries(SORT_LABEL).map(([value, label]) => ({ value, label }));

/** "earliest" keeps the backend's departure order; the others follow the backend's own ranking of the compared set. */
export function sortPlanned(journeys, sortKey) {
  const strategy = SORT_STRATEGY[sortKey];
  if (!strategy) return [...journeys];
  return [...journeys].sort((a, b) => (a.ranks?.[strategy] ?? 1e9) - (b.ranks?.[strategy] ?? 1e9) || a.departure.localeCompare(b.departure) || a.id.localeCompare(b.id));
}

/** Display filters over the returned set. They hide journeys; they never change what the server was asked. */
export function applyPlannedFilters(journeys, f) {
  return journeys.filter((j) => {
    if (f.route && !busLegs(j).some((l) => l.route.route_id === f.route)) return false;
    if (f.maxDuration != null && durationMinutes(j) > f.maxDuration) return false;
    if (f.departFrom && clockOf(j.departure) < f.departFrom) return false;
    if (f.departTo && clockOf(j.departure) > f.departTo) return false;
    return true;
  });
}

export function plannedRoutesIn(journeys) {
  const map = new Map();
  for (const j of journeys) {
    for (const l of busLegs(j)) {
      const e = map.get(l.route.route_id) ?? { id: l.route.route_id, name: l.route.display_name, count: 0 };
      e.count += 1;
      map.set(l.route.route_id, e);
    }
  }
  return [...map.values()].sort((a, b) => a.name.localeCompare(b.name, 'en', { numeric: true }));
}

export function plannedDurationSteps(journeys) {
  if (!journeys.length) return [];
  const max = Math.max(...journeys.map(durationMinutes));
  return [15, 30, 45, 60, 90, 120, 180].filter((s) => s < max);
}

/** Badges for the strategies this journey wins (the backend computed them over the compared set). */
export const labelsOf = (j) => (j.labels ?? []).map((k) => STRATEGY_LABEL[k]).filter(Boolean);

/** "3 min", "1 h 5 min" from seconds (rounded to whole minutes; sub-minute values shown as "<1 min"). */
export function formatSeconds(s) {
  if (s == null) return '';
  if (s > 0 && s < 60) return '<1 min';
  const m = minutes(s);
  if (m < 60) return `${m} min`;
  return m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${Math.floor(m / 60)} h`;
}

/** The link to a planned journey: the id is the journey (the backend re-validates it on open). */
export const plannedJourneyPath = (journey) => `/journeys/${encodeURIComponent(journey.id)}`;
export const isPlannedId = (id) => typeof id === 'string' && id.startsWith('j1.');

/** Journey summary line for screen readers and cards. */
export function summarize(j) {
  const names = busLegs(j).map((l) => l.route.display_name);
  return j.metrics.transfers === 0 ? `Direct on ${names[0]}` : `${names.join(' then ')} with one transfer`;
}
