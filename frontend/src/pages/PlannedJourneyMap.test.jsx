import { screen, waitFor, within } from '@testing-library/react';
import { act } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fixtures, installFetch, renderApp } from '../test/harness.jsx';

// The map boundary is replaced by a probe that exposes exactly what the page hands to the map.
const probe = vi.hoisted(() => ({ props: null }));
vi.mock('../features/map/LazyMapView.jsx', () => ({
  default: (props) => {
    probe.props = props;
    return <div data-testid="map-probe" data-selected={props.selectedStopId ?? ''} data-lines={props.data.lines?.features.length ?? 0} data-status={props.data.status} />;
  },
}));

const D = fixtures.planDetailTransfer;
const URL_ = `/journeys/${encodeURIComponent(D.id)}`;
const buses = D.legs.filter((l) => l.type === 'bus');
beforeEach(() => { probe.props = null; });

describe('planned journey map <-> timeline', () => {
  it('hands the map exactly the backend geometry of every leg, in leg order, with the legend naming each bus', async () => {
    installFetch();
    renderApp(URL_);
    await waitFor(() => expect(screen.getByTestId('map-probe')).toHaveAttribute('data-lines', '2'));
    const lines = probe.props.data.lines.features;
    buses.forEach((leg, i) => expect(lines[i].geometry.coordinates).toEqual(leg.geometry.coordinates));
    const legend = screen.getByRole('list', { name: 'Map legend' });
    for (const leg of buses) expect(within(legend).getByText(`Bus ${leg.route.display_name}`)).toBeInTheDocument();
    expect(within(legend).getByText('Transfer stop')).toBeInTheDocument();
    expect(screen.getByText(/Bus paths are drawn from the published GTFS shapes/)).toBeInTheDocument();
  });

  it('selecting a leg in the timeline highlights that leg on the map, and toggling clears it', async () => {
    installFetch();
    const { user } = renderApp(URL_);
    await screen.findByRole('list', { name: 'Journey timeline' });
    const heads = screen.getAllByRole('button', { name: /^.*Bus / });
    const second = heads.find((b) => b.textContent.includes(`Bus ${buses[1].route.display_name}`));
    expect(second).toHaveAttribute('aria-pressed', 'false');
    await user.click(second);
    expect(second).toHaveAttribute('aria-pressed', 'true');
    await waitFor(() => expect(probe.props.data.lines.features.map((f) => f.properties.selected)).toEqual([false, true]));
    expect(probe.props.data.lines.features[0].properties.dimmed).toBe(true);
    await user.click(second);
    await waitFor(() => expect(probe.props.data.lines.features.map((f) => f.properties.selected)).toEqual([false, false]));
  });

  it('hovering a timeline stop highlights it on the map and clicking a stop on the map highlights its row and its leg', async () => {
    installFetch();
    const { user } = renderApp(URL_);
    const timeline = await screen.findByRole('list', { name: 'Journey timeline' });
    const board = buses[0].board;
    const link = within(timeline).getAllByRole('link').find((a) => a.getAttribute('href') === `/stops/${board.stop_id}`);
    await user.hover(link);
    await waitFor(() => expect(screen.getByTestId('map-probe')).toHaveAttribute('data-selected', board.stop_id));
    await user.unhover(link);
    await waitFor(() => expect(screen.getByTestId('map-probe')).toHaveAttribute('data-selected', ''));
    const target = buses[1].alight.stop_id;
    await act(async () => probe.props.onSelectStop(target));
    expect(document.querySelector(`[data-stop-id="${target}"]`)).toHaveClass('tl-stop--active');
    expect(screen.getByRole('link', { name: 'Open stop page' })).toHaveAttribute('href', `/stops/${target}`);
    await waitFor(() => expect(probe.props.data.lines.features.map((f) => f.properties.selected)).toEqual([false, true]));
  });

  it('says honestly when a leg has no route path, draws no line for it, and still lists its stops', async () => {
    const broken = structuredClone(D);
    broken.legs.filter((l) => l.type === 'bus')[1].geometry = { status: 'no_shape', reason: 'trip_has_no_shape_id' };
    broken.geometry_status = 'partial';
    installFetch((u) => (u.pathname.includes('/journeys/plan/') ? { status: 200, body: broken } : undefined));
    renderApp(URL_);
    await waitFor(() => expect(screen.getByTestId('map-probe')).toHaveAttribute('data-status', 'partial'));
    expect(screen.getByTestId('map-probe')).toHaveAttribute('data-lines', '1');
    expect(screen.getByText(/no line is drawn in its place/)).toBeInTheDocument();
    expect(screen.getByText(/Route path not available for this bus/)).toBeInTheDocument();
    expect(screen.getByText(/not available for every bus/)).toBeInTheDocument();
  });

  it('does not draw a walking path between transfer stops and says why', async () => {
    installFetch();
    renderApp(`/journeys/${encodeURIComponent(fixtures.planDetailWalk.id)}`);
    await waitFor(() => expect(screen.getByTestId('map-probe')).toHaveAttribute('data-lines', '2'));
    expect(screen.getByText(/The walk between transfer stops is not drawn: no footpath data exists/)).toBeInTheDocument();
    expect(probe.props.data.lines.features).toHaveLength(2);       // two bus legs only
  });

  it('offers an Itinerary | Map switch (phones show one at a time) and a phone leg selection jumps to the map', async () => {
    installFetch();
    const { user } = renderApp(URL_);
    await screen.findByRole('list', { name: 'Journey timeline' });
    const layout = document.querySelector('.map-layout--planned');
    expect(layout).toHaveAttribute('data-view', 'list');
    const group = screen.getByRole('group', { name: 'Show itinerary or map' });
    await user.click(within(group).getByRole('button', { name: 'Map' }));
    expect(layout).toHaveAttribute('data-view', 'map');
    expect(within(group).getByRole('button', { name: 'Map' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(within(group).getByRole('button', { name: 'Itinerary' }));
    expect(layout).toHaveAttribute('data-view', 'list');
    window.matchMedia = vi.fn().mockReturnValue({ matches: true, addEventListener() {}, removeEventListener() {} });   // behave like a phone
    try {
      await user.click(screen.getAllByRole('button', { name: /Bus / })[0]);
      expect(layout).toHaveAttribute('data-view', 'map');
    } finally { delete window.matchMedia; }
  });
});
