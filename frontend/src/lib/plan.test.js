import { describe, expect, it } from 'vitest';
import plan from '../test/fixtures/plan-106-216.json';
import detailTransfer from '../test/fixtures/plan-detail-transfer.json';
import detailDirect from '../test/fixtures/plan-detail-direct.json';
import { journeyMapData, LEG_COLORS } from './geo.js';
import { applyPlannedFilters, availableSorts, busLegs, formatSeconds, isPlannedId, plannedDurationSteps, plannedRoutesIn, sortPlanned, summarize } from './plan.js';
import { shiftDeparture } from './time.js';

const J = plan.journeys;

describe('planned journey view-model (real recorded backend response)', () => {
  it('orders by the backend ranking and breaks ties by departure then id (stable)', () => {
    const sorted = sortPlanned(J, 'fastest');
    expect(sorted.map((j) => j.ranks.fastest)).toEqual([...sorted.map((j) => j.ranks.fastest)].sort((a, b) => a - b));
    expect(sorted[0].id).toBe(plan.best.fastest);
    expect(sortPlanned(J, 'earliest').map((j) => j.id)).toEqual(J.map((j) => j.id));         // backend departure order is kept
    expect(sortPlanned(J, 'unknown-key').map((j) => j.id)).toEqual(J.map((j) => j.id));
    expect(J.map((j) => j.id)).toEqual(J.map((j) => j.id));                                   // input untouched
  });

  it('only offers orderings that can change the order of THIS set', () => {
    const direct = J.filter((j) => j.metrics.transfers === 0);
    expect(availableSorts(direct).map((s) => s.value)).toEqual(['earliest', 'fastest', 'arrival']);
    expect(availableSorts(J).map((s) => s.value)).toEqual(['earliest', 'fastest', 'arrival', 'transfers', 'walking', 'balanced']);
  });

  it('filters by route, duration and departure window without touching other journeys', () => {
    const route = busLegs(J[0])[0].route.route_id;
    expect(applyPlannedFilters(J, { route }).every((j) => busLegs(j).some((l) => l.route.route_id === route))).toBe(true);
    expect(applyPlannedFilters(J, { maxDuration: 1 })).toEqual([]);
    expect(applyPlannedFilters(J, { departFrom: '08:30', departTo: '08:59' }).every((j) => j.departure.slice(11, 16) >= '08:30' && j.departure.slice(11, 16) <= '08:59')).toBe(true);
    expect(applyPlannedFilters(J, {})).toHaveLength(J.length);
  });

  it('lists the routes present and duration cut-offs that would exclude something', () => {
    const routes = plannedRoutesIn(J);
    expect(routes.length).toBeGreaterThan(3);
    expect(routes.reduce((n, r) => n + r.count, 0)).toBe(J.reduce((n, j) => n + busLegs(j).length, 0));
    const max = Math.max(...J.map((j) => Math.round(j.metrics.duration_s / 60)));
    expect(plannedDurationSteps(J).every((s) => s < max)).toBe(true);
    expect(plannedDurationSteps([])).toEqual([]);
  });

  it('formats seconds honestly (sub-minute is "<1 min", never "0 min")', () => {
    expect(formatSeconds(30)).toBe('<1 min');
    expect(formatSeconds(0)).toBe('0 min');
    expect(formatSeconds(300)).toBe('5 min');
    expect(formatSeconds(3900)).toBe('1 h 5 min');
    expect(formatSeconds(7200)).toBe('2 h');
  });

  it('recognises planned ids and summarises without inventing anything', () => {
    expect(isPlannedId(J[0].id)).toBe(true);
    expect(isPlannedId('72_06_40')).toBe(false);
    expect(summarize(J.find((j) => j.metrics.transfers === 0))).toMatch(/^Direct on /);
    expect(summarize(J.find((j) => j.metrics.transfers === 1))).toMatch(/ then .* with one transfer$/);
  });

  it('shifts a local departure across midnight and month ends without any timezone', () => {
    expect(shiftDeparture('2026-11-11T08:00', 120)).toBe('2026-11-11T10:00');
    expect(shiftDeparture('2026-11-30T23:30', 120)).toBe('2026-12-01T01:30');
    expect(shiftDeparture('garbage', 5)).toBe('garbage');
  });
});

describe('journeyMapData (what the map draws for a backend journey)', () => {
  it('draws one line per bus leg from the real shape, with distinct colours, and marks the transfer stops', () => {
    const d = journeyMapData(detailTransfer);
    const buses = busLegs(detailTransfer);
    expect(d.status).toBe('ok');
    expect(d.lines.features).toHaveLength(2);
    expect(d.lines.features.map((f) => f.properties.color)).toEqual(LEG_COLORS.slice(0, 2));
    buses.forEach((leg, i) => expect(d.lines.features[i].geometry.coordinates).toEqual(leg.geometry.coordinates));
    const roles = (stopId) => d.stops.features.filter((f) => f.properties.stopId === stopId).map((f) => f.properties.role);
    expect(roles(buses[0].alight.stop_id)).toContain('transfer');
    expect(roles(buses[1].board.stop_id)).toContain('transfer');
    expect(roles(buses[0].board.stop_id)).toContain('board');
    expect(roles(buses[1].alight.stop_id)).toContain('alight');
  });

  it('uses only backend stop ids and coordinates, and no line for a walking transfer', () => {
    const d = journeyMapData(detailTransfer);
    const known = new Set(busLegs(detailTransfer).flatMap((l) => l.stops.map((s) => s.stop_id)));
    expect(d.stops.features.every((f) => known.has(f.properties.stopId))).toBe(true);
    expect(d.lines.features.every((f) => f.properties.legIndex === 0 || f.properties.legIndex === 1)).toBe(true);
    expect(d.line).toBeNull();
  });

  it('selecting a leg emphasises it, dims the others and fits the view to that leg only', () => {
    const all = journeyMapData(detailTransfer);
    const second = journeyMapData(detailTransfer, 1);
    expect(second.lines.features.map((f) => [f.properties.selected, f.properties.dimmed])).toEqual([[false, true], [true, false]]);
    expect(second.stops.features.filter((f) => f.properties.legIndex === 0).every((f) => f.properties.dimmed)).toBe(true);
    const inside = (b, a) => b[0][0] >= a[0][0] && b[0][1] >= a[0][1] && b[1][0] <= a[1][0] && b[1][1] <= a[1][1];
    expect(inside(second.bounds, all.bounds)).toBe(true);
    expect(second.bounds).not.toEqual(all.bounds);                 // the view really narrows to the selected leg
  });

  it('a leg without a real shape draws NO line and says so (never a straight line through its stops)', () => {
    const broken = structuredClone(detailTransfer);
    busLegs(broken)[1].geometry = { status: 'no_shape', reason: 'trip_has_no_shape_id', coordinates: [] };
    const d = journeyMapData(broken);
    expect(d.status).toBe('partial');
    expect(d.lines.features).toHaveLength(1);
    expect(d.missing).toEqual([{ legIndex: 1, routeName: busLegs(broken)[1].route.display_name, status: 'no_shape' }]);
    expect(d.message).toMatch(/no line is drawn in its place/);
    expect(d.stops.features.some((f) => f.properties.legIndex === 1)).toBe(true);     // its stops are still shown
    const none = structuredClone(broken);
    busLegs(none)[0].geometry = { status: 'unreliable_projection', coordinates: [] };
    expect(journeyMapData(none).status).toBe('no_shape');
    expect(journeyMapData(none).lines.features).toEqual([]);
  });

  it('a direct journey has one line and no transfer marker', () => {
    const d = journeyMapData(detailDirect);
    expect(d.lines.features).toHaveLength(1);
    expect(d.stops.features.some((f) => f.properties.role === 'transfer')).toBe(false);
  });
});
