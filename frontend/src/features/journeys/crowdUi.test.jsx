import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import CrowdStatus from './CrowdStatus.jsx';
import ItineraryTimeline from './ItineraryTimeline.jsx';

const stop = (id, seq, role) => ({ stop_id: id, stop_name: `Stop ${id}`, stop_lat: 28.6, stop_lon: 77.2, stop_sequence: seq, arrival: '2026-11-09T08:00:00', departure: '2026-11-09T08:00:00', role });
const leg = (crowd) => ({ type: 'bus', route: { route_id: 'R', display_name: '101' }, trip_id: 'T', in_vehicle_s: 600, intermediate_stop_count: 1, geometry: { status: 'not_requested' }, crowd,
  stops: [stop('A', 1, 'board'), stop('B', 2, 'intermediate'), stop('C', 3, 'alight')] });
const seg = (o) => ({ from_stop_id: 'A', to_stop_id: 'B', from_sequence: 1, to_sequence: 2, kind: 'historical', category: 'moderate', category_label: 'Moderate', sample_count: 24, service_days: 24, profile_status: 'valid', explanation: 'Based on 24 observed trip(s) on this segment.', ...o });
const renderTl = (l) => render(<MemoryRouter><ItineraryTimeline legs={[l]} serviceDate="2026-11-09" /></MemoryRouter>);

describe('CrowdStatus', () => {
  it('shows the honest unavailable state', () => {
    render(<CrowdStatus crowd={{ status: 'NOT_AVAILABLE' }} />);
    expect(screen.getByText('Historical crowd data unavailable.')).toBeInTheDocument();
    expect(screen.queryByText(/live/i)).not.toBeInTheDocument();
  });
  it('shows level and kind when available, and a synthetic warning when flagged', () => {
    render(<CrowdStatus variant="full" crowd={{ status: 'AVAILABLE', highest_category: 'moderate', kinds: ['historical'], synthetic: true }} />);
    expect(screen.getByText('Crowd: Moderate')).toBeInTheDocument();
    expect(screen.getByText(/not real passenger observations/i)).toBeInTheDocument();
    expect(screen.getByText(/not a live count/i)).toBeInTheDocument();
  });
});

describe('segment crowd in the timeline', () => {
  it('lists each directed segment with its kind and sample count, and marks missing ones', () => {
    renderTl(leg({ status: 'partial', segments_total: 2, segments_available: 1, segments: [seg(), seg({ from_stop_id: 'B', to_stop_id: 'C', from_sequence: 2, to_sequence: 3, kind: 'unavailable', category: null })] }));
    const rows = screen.getAllByRole('listitem').filter((li) => li.classList.contains('crowd-seg'));
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText('Moderate')).toBeInTheDocument();
    expect(within(rows[0]).getByText(/Historical · 24 trips/)).toBeInTheDocument();
    expect(within(rows[1]).getByText('No crowd data')).toBeInTheDocument();
    expect(screen.getByText(/1 of 2 with data/)).toBeInTheDocument();
  });
  it('says plainly when a whole bus has no data and shows nothing when crowd is absent', () => {
    const { unmount } = renderTl(leg({ status: 'unavailable', reason: 'ETM passenger data not connected.' }));
    expect(screen.getByText(/no data for this bus/i)).toBeInTheDocument();
    unmount();
    renderTl(leg(undefined));
    expect(screen.queryByText(/crowd/i)).not.toBeInTheDocument();
  });
});
