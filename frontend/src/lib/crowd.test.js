import { describe, expect, it } from 'vitest';
import { describeCrowd, describeSegment, CROWD_NO_DATA_COLOR, CROWD_LEVELS } from './crowd.js';
import { journeyMapData } from './geo.js';

const seg = (o) => ({ from_stop_id: 'A', to_stop_id: 'B', from_sequence: 1, to_sequence: 2, kind: 'historical', category: 'moderate', sample_count: 24, profile_status: 'valid', ...o });

describe('describeCrowd', () => {
  it('keeps the Phase 5 unavailable wording for missing or NOT_AVAILABLE crowd', () => {
    for (const c of [undefined, null, { status: 'NOT_AVAILABLE' }]) {
      const d = describeCrowd(c);
      expect(d).toMatchObject({ available: false, title: 'Historical crowd data unavailable.', detail: 'ETM passenger data not connected.' });
    }
  });
  it('describes available and partial crowd with its data kind, never "live"', () => {
    const d = describeCrowd({ status: 'PARTIAL', highest_category: 'high', kinds: ['historical'], segments_available: 3, segments_total: 7 });
    expect(d).toMatchObject({ available: true, partial: true, title: 'Crowd: High' });
    expect(d.detail).toBe('Historical · 3 of 7 segments have data');
    expect(JSON.stringify(d)).not.toMatch(/live/i);
  });
  it('flags synthetic data and reports unknown statuses as unknown', () => {
    expect(describeCrowd({ status: 'AVAILABLE', highest_category: 'low', kinds: ['historical'], synthetic: true }).synthetic).toBe(true);
    expect(describeCrowd({ status: 'WEIRD' }).available).toBe(false);
  });
});

describe('describeSegment', () => {
  it('shows unavailable segments neutrally with no level', () => {
    const d = describeSegment(seg({ kind: 'unavailable', category: null, reason: 'No data' }));
    expect(d).toMatchObject({ available: false, color: CROWD_NO_DATA_COLOR, title: 'No crowd data' });
  });
  it('shows level, kind and sample count; marks stale data', () => {
    expect(describeSegment(seg()).detail).toBe('Historical · 24 trips');
    expect(describeSegment(seg({ profile_status: 'stale' })).detail).toContain('may be out of date');
  });
  it('shows passenger counts, not a level, when capacity was unknown', () => {
    const d = describeSegment(seg({ category: null, median_load: 12.4 }));
    expect(d.title).toBe('~12 passengers');
    expect(d.level).toBeNull();
  });
});

describe('journeyMapData crowd overlay', () => {
  const stops = [{ stop_id: 'A', stop_name: 'A', stop_lat: 28.6, stop_lon: 77.2, stop_sequence: 1, role: 'board' }, { stop_id: 'C', stop_name: 'C', stop_lat: 28.62, stop_lon: 77.22, stop_sequence: 3, role: 'alight' }];
  const geom = (c) => ({ status: 'ok', coordinates: c });
  const journey = { legs: [{ type: 'bus', route: { display_name: '1' }, board: stops[0], alight: stops[1], stops, geometry: geom([[77.2, 28.6], [77.21, 28.61], [77.22, 28.62]]),
    crowd: { segments: [
      seg({ category: 'high', geometry: geom([[77.2, 28.6], [77.21, 28.61]]) }),
      seg({ from_sequence: 2, kind: 'unavailable', category: null }),
    ] } }] };
  it('draws only segments that have data, in their level colour, over a neutral base', () => {
    const d = journeyMapData(journey, null, { crowd: true });
    expect(d.crowdLines.features).toHaveLength(1);
    expect(d.crowdLines.features[0].properties.color).toBe(CROWD_LEVELS.high.color);
    expect(d.lines.features[0].properties.color).toBe(CROWD_NO_DATA_COLOR);
  });
  it('is unchanged when crowd mode is off', () => {
    const d = journeyMapData(journey, null);
    expect(d.crowdLines.features).toHaveLength(0);
    expect(d.lines.features[0].properties.color).not.toBe(CROWD_NO_DATA_COLOR);
  });
});
