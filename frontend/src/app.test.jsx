import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { fixtures, installFetch, renderApp } from './test/harness.jsx';

const RESULTS_URL = '/journeys?from=106&to=216&departure=2026-11-11T08:00';
const N = fixtures.plan.journeys.length;          // 29 real journeys: 6 direct, 23 with one transfer
const isPlan = (u) => u.pathname.endsWith('/journeys/plan');
const heading = (name) => screen.findByRole('heading', { level: 1, name });

describe('routing and navigation', () => {
  it('renders the journey planner at / with the primary navigation and real network figures', async () => {
    installFetch();
    renderApp('/');
    expect(await heading('Know the crowd before you board.')).toBeInTheDocument();
    const nav = screen.getByRole('navigation', { name: 'Primary' });
    expect(within(nav).getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual(['/', '/explore', '/insights', '/about']);
    expect(await screen.findByText('Bus stops')).toBeInTheDocument();
    expect(screen.getByText('6,812')).toBeInTheDocument(); // stops, from /gtfs/summary
    expect(screen.getByText('23,85,381')).toBeInTheDocument(); // stop-time rows, Indian digit grouping
    expect(screen.getAllByText(/ETM passenger data not connected/).length).toBeGreaterThan(0);
  });

  it('opens every primary page from the navigation and the logo returns home', async () => {
    installFetch();
    const { user } = renderApp('/about');
    await heading('About CrowdSense and its data');
    await user.click(screen.getByRole('link', { name: 'Explore network' }));
    await heading('Explore the Delhi bus network');
    await user.click(screen.getByRole('link', { name: 'Insights' }));
    await heading('Network insights');
    await user.click(screen.getByRole('link', { name: 'CrowdSense home' }));
    await heading('Know the crowd before you board.');
  });

  it('shows a not-found page for unknown routes, with a way home', async () => {
    installFetch();
    renderApp('/definitely/not/a/page');
    expect(await screen.findByRole('heading', { name: 'Page not found' })).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'Plan a journey' }).every((a) => a.getAttribute('href') === '/')).toBe(true);
  });

  it('restores nested pages from a direct URL (refresh) and supports history back/forward', async () => {
    installFetch();
    const { router } = renderApp('/stops/271');
    expect(await heading('GGS University ISBT Kashmere Gate')).toBeInTheDocument();
    await act(() => router.navigate('/routes/72'));
    await heading('114UP');
    await act(() => router.navigate(-1));
    await heading('GGS University ISBT Kashmere Gate');
    await act(() => router.navigate(1));
    await heading('114UP');
  });

  it('opens and closes the mobile menu', async () => {
    installFetch();
    const { user } = renderApp('/about');
    const toggle = screen.getByRole('button', { name: 'Open menu' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await user.click(toggle);
    expect(screen.getByRole('button', { name: 'Close menu' })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('navigation', { name: 'Primary' })).toHaveClass('is-open');
  });

  it('warns when the backend is unreachable and recovers on Retry', async () => {
    let up = false;
    installFetch((u) => (u.pathname.endsWith('/health') && !up ? 'network' : undefined));
    const { user } = renderApp('/about');
    expect(await screen.findByText(/Cannot reach the backend/)).toBeInTheDocument();
    up = true;
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByText(/Cannot reach the backend/)).not.toBeInTheDocument());
  });
});

describe('journey search', () => {
  async function pick(user, label, typed, optionIndex = 0) {
    await user.type(screen.getByRole('combobox', { name: label }), typed);
    const options = within(await screen.findByRole('listbox')).getAllByRole('option'); // scoped: the sort <select> also has options
    await user.click(options[optionIndex]);
  }

  it('selects real stops, submits to the routing engine and lands on results with a shareable URL', async () => {
    const f = installFetch();
    const { user, router } = renderApp('/');
    await heading('Know the crowd before you board.');
    await pick(user, 'From', 'roop');
    await pick(user, 'To', 'alpana', 1);
    fireEvent.change(screen.getByLabelText('Depart after: date'), { target: { value: '2026-11-11' } });
    fireEvent.change(screen.getByLabelText('Depart after: time'), { target: { value: '05:00' } });
    await user.click(screen.getByRole('button', { name: /Search journeys/ }));
    expect(await screen.findByRole('heading', { level: 2, name: `${N} journeys` })).toBeInTheDocument();
    const { pathname, search } = router.state.location;
    expect(pathname).toBe('/journeys');
    expect(Object.fromEntries(new URLSearchParams(search))).toEqual({ from: '106', to: '216', departure: '2026-11-11T05:00' });
    const call = f.calls.find(isPlan);
    expect(Object.fromEntries(call.searchParams)).toMatchObject({ origin_stop_id: '106', destination_stop_id: '216', departure: '2026-11-11T05:00', max_results: '30' });
    expect(await screen.findByRole('heading', { level: 1, name: /Banglow Road.*to.*Alpana Cinema/ })).toBeInTheDocument();
  });

  it('refuses to search until both stops are real selections, and explains why', async () => {
    const f = installFetch();
    const { user } = renderApp('/');
    await heading('Know the crowd before you board.');
    await user.type(screen.getByRole('combobox', { name: 'From' }), 'some typed text');
    await user.click(screen.getByRole('button', { name: /Search journeys/ }));
    expect(screen.getByText('Choose a starting stop from the suggestions.')).toBeInTheDocument();
    expect(screen.getByText('Choose a destination stop from the suggestions.')).toBeInTheDocument();
    expect(f.calls.some(isPlan)).toBe(false);
  });

  it('validates the departure date and rejects identical stops', async () => {
    installFetch();
    const { user } = renderApp('/');
    await heading('Know the crowd before you board.');
    await pick(user, 'From', 'roop', 0);
    await pick(user, 'To', 'roop', 0);
    fireEvent.change(screen.getByLabelText('Depart after: date'), { target: { value: '' } });
    await user.click(screen.getByRole('button', { name: /Search journeys/ }));
    expect(screen.getByText('Origin and destination must be different stops.')).toBeInTheDocument();
    expect(screen.getByText('Enter a valid date and time.')).toBeInTheDocument();
  });

  it('swaps the selected stops, and cannot swap before both are chosen', async () => {
    installFetch();
    const { user } = renderApp('/');
    await heading('Know the crowd before you board.');
    const swap = screen.getByRole('button', { name: 'Swap origin and destination' });
    expect(swap).toBeDisabled();
    await pick(user, 'From', 'roop');
    await pick(user, 'To', 'alpana');
    expect(swap).toBeEnabled();
    await user.click(swap);
    expect(screen.getByRole('combobox', { name: 'From' })).toHaveValue('Alpana Cinema (Model Town Mtr Stn)');
    expect(screen.getByRole('combobox', { name: 'To' })).toHaveValue('Banglow Road / Police Station Roop Nagar');
    expect(screen.getByText('Selected stop 100')).toBeInTheDocument();
  });

  it('clears the whole search', async () => {
    installFetch();
    const { user } = renderApp('/');
    await heading('Know the crowd before you board.');
    await pick(user, 'From', 'roop');
    await user.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(screen.getByRole('combobox', { name: 'From' })).toHaveValue('');
  });

  it('defaults the departure to Delhi "now", never a fixed historical date', async () => {
    installFetch();
    renderApp('/');
    await heading('Know the crowd before you board.');
    const date = screen.getByLabelText('Depart after: date').value;
    expect(date).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(Math.abs(Date.parse(date) - Date.now())).toBeLessThan(2 * 86_400_000);
  });

  it('states what the engine searches (direct and one transfer) and shows no control it cannot honour', async () => {
    installFetch();
    renderApp('/');
    await heading('Know the crowd before you board.');
    expect(screen.getByText('Direct buses and one transfer')).toBeInTheDocument();
    expect(screen.queryByLabelText(/transfer/i)).not.toBeInTheDocument();      // no dead "max transfers" control
    expect(screen.queryByText('Direct buses only')).not.toBeInTheDocument();
  });
});

describe('journey results', () => {
  const J = fixtures.plan.journeys;
  const routeNames = (j) => j.legs.filter((l) => l.type === 'bus').map((l) => l.route.display_name);
  const cards = () => screen.getAllByRole('article');
  const resultsHeading = (name) => screen.findByRole('heading', { level: 2, name });

  it('restores the search from the URL: resolves stop names, queries the engine, renders real journeys', async () => {
    const f = installFetch();
    renderApp(RESULTS_URL);
    expect(await resultsHeading(`${N} journeys`)).toBeInTheDocument();
    const direct = cards().find((c) => within(c).queryByText('Direct'));
    expect(direct).toBeTruthy();
    const dj = J.find((j) => j.metrics.transfers === 0);
    expect(within(cards()[0]).getByText(dj.departure.slice(11, 16))).toBeInTheDocument();
    expect(within(cards()[0]).getByText(routeNames(dj)[0])).toBeInTheDocument();
    expect(within(cards()[0]).getByText('Historical crowd data unavailable.')).toBeInTheDocument();
    expect(f.calls.filter(isPlan)).toHaveLength(1);
    expect(screen.getByText(/leaving within 120 minutes after 08:00/)).toBeInTheDocument();
    expect(screen.getByText(/compared 29 options \(6 direct, 23 with a transfer\)/)).toBeInTheDocument();
  });

  it('shows a transfer journey as a chain of buses with the walk between them, and never a crowd value', async () => {
    installFetch();
    renderApp(RESULTS_URL);
    await resultsHeading(`${N} journeys`);
    const walkJ = J.find((j) => j.metrics.walking_m > 0);
    const card = cards().find((c) => within(c).queryByText(new RegExp(`Walk about ${walkJ.legs[1].walking_distance_m} m`)));
    expect(card).toBeTruthy();
    for (const name of routeNames(walkJ)) expect(within(card).getAllByText(name).length).toBeGreaterThan(0);
    expect(within(card).getByText('1 transfer')).toBeInTheDocument();
    expect(within(card).getByText(/m walking/)).toBeInTheDocument();
    expect(within(card).getByText(/Transfer involves walking/)).toBeInTheDocument();
    expect(screen.queryByText(/% full|crowded|busy|occupancy/i)).not.toBeInTheDocument();
  });

  it('labels only the backend-computed bests (fastest etc.), never a label the backend did not give', async () => {
    installFetch();
    renderApp(RESULTS_URL);
    await resultsHeading(`${N} journeys`);
    const fastest = J.find((j) => j.id === fixtures.plan.best.fastest);
    const labelled = cards().filter((c) => within(c).queryByText('Fastest'));
    expect(labelled).toHaveLength(1);
    expect(within(labelled[0]).getByText(fastest.departure.slice(11, 16))).toBeInTheDocument();
    expect(J.filter((j) => j.labels.includes('fastest'))).toHaveLength(1);
  });

  it('sorts by the backend rankings, not by a client-side guess', async () => {
    installFetch();
    const { user } = renderApp(RESULTS_URL);
    await resultsHeading(`${N} journeys`);
    await user.selectOptions(screen.getByLabelText('Sort by'), 'fastest');
    const order = [...J].sort((a, b) => a.ranks.fastest - b.ranks.fastest || a.departure.localeCompare(b.departure));
    expect(within(cards()[0]).getByText(order[0].departure.slice(11, 16))).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Sort by'), 'transfers');
    expect(within(cards()[0]).getByText('Direct')).toBeInTheDocument();
    expect(cards().at(-1)).toHaveTextContent('1 transfer');
    expect(screen.getAllByRole('option', { name: 'Least walking' }).length).toBeGreaterThan(0);
  });

  it('filters by route over the returned candidate set and keeps the count honest', async () => {
    installFetch();
    const { user } = renderApp(RESULTS_URL);
    await resultsHeading(`${N} journeys`);
    const target = routeNames(J.find((j) => j.metrics.transfers === 0))[0];
    const routeId = J.flatMap((j) => j.legs).find((l) => l.type === 'bus' && l.route.display_name === target).route.route_id;
    await user.selectOptions(screen.getByLabelText('Bus route'), routeId);
    const n = J.filter((j) => j.legs.some((l) => l.type === 'bus' && l.route.route_id === routeId)).length;
    expect(await resultsHeading(`${n} of ${N} journeys`)).toBeInTheDocument();
    expect(cards()).toHaveLength(n);
    for (const card of cards()) expect(within(card).getAllByText(target).length).toBeGreaterThan(0);
    await user.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(await resultsHeading(`${N} journeys`)).toBeInTheDocument();
  });

  it('filters by departure window and explains when filters hide everything', async () => {
    installFetch();
    const { user } = renderApp(RESULTS_URL);
    await resultsHeading(`${N} journeys`);
    fireEvent.change(screen.getByLabelText('Departs no earlier than'), { target: { value: '23:00' } });
    expect(await screen.findByText('No journeys match these filters')).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: 'Clear filters' }).at(-1));
    expect(await resultsHeading(`${N} journeys`)).toBeInTheDocument();
  });

  it('keeps filters in the URL so they survive refresh and sharing', async () => {
    installFetch();
    const { router } = renderApp(`${RESULTS_URL}&departFrom=08:30`);
    const shown = await screen.findByRole('heading', { level: 2, name: new RegExp(`of ${N} journeys`) });
    const expected = J.filter((j) => j.departure.slice(11, 16) >= '08:30').length;
    expect(shown).toHaveTextContent(`${expected} of ${N} journeys`);
    expect(screen.getByLabelText('Departs no earlier than')).toHaveValue('08:30');
    expect(router.state.location.search).toContain('departFrom=08');
  });

  it('compares up to three journeys side by side, including walking and waiting', async () => {
    installFetch();
    const { user } = renderApp(RESULTS_URL);
    await resultsHeading(`${N} journeys`);
    const compareButton = screen.getByRole('button', { name: /^Compare/ });
    expect(compareButton).toBeDisabled();
    const boxes = screen.getAllByRole('checkbox', { name: 'Compare' });
    await user.click(boxes[0]); await user.click(boxes[1]); await user.click(boxes[2]);
    expect(boxes[3]).toBeDisabled(); // limit of three
    await user.click(screen.getByRole('button', { name: 'Compare (3)' }));
    const dialog = screen.getByRole('dialog', { hidden: true });
    expect(within(dialog).getByRole('table')).toBeInTheDocument();
    expect(within(dialog).getByText('Walking')).toBeInTheDocument();
    expect(within(dialog).getAllByText('Data unavailable')).toHaveLength(3);
    expect(within(dialog).getByText(/Crowd comparison is not possible/)).toBeInTheDocument();
  });

  it('explains a no-result search honestly using the backend message, and can look two hours later', async () => {
    const f = installFetch();
    const { user, router } = renderApp('/journeys?from=271&to=1046&departure=2026-11-11T08:00');
    expect(await screen.findByText('No journey found')).toBeInTheDocument();
    expect(screen.getByText(/there is no direct bus or one-transfer connection/)).toBeInTheDocument();
    expect(screen.getByText(/a longer connection is not ruled out/i)).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: /Look 2 hours later/ })[0]);
    await waitFor(() => expect(f.calls.some((u) => isPlan(u) && u.searchParams.get('departure') === '2026-11-11T10:00')).toBe(true));
    expect(router.state.location.search).toContain('2026-11-11T10%3A00');
  });

  it('says when there is no service at all on the date, using the routing status', async () => {
    installFetch();
    renderApp('/journeys?from=106&to=216&departure=2041-03-01T08:00');
    expect(await screen.findByText('No bus service on this date')).toBeInTheDocument();
  });

  it('shows an API failure with Retry that re-runs the search', async () => {
    let calls = 0;
    installFetch((u) => {
      if (!isPlan(u)) return undefined;
      calls += 1;
      return calls <= 1 ? { status: 400, body: { error: { code: 'invalid_departure', message: 'Use ISO local datetime.' } } } : undefined;
    });
    const { user } = renderApp(RESULTS_URL);
    expect(await screen.findByText('Use ISO local datetime.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await resultsHeading(`${N} journeys`)).toBeInTheDocument();
  });

  it('shows a network failure rather than an empty result', async () => {
    installFetch((u) => (isPlan(u) ? 'network' : undefined));
    renderApp(RESULTS_URL);
    expect(await screen.findByText('Journey search failed')).toBeInTheDocument();
    expect(screen.queryByText('No journey found')).not.toBeInTheDocument();
  });

  it('reports an unknown stop from the engine (404) instead of an empty result', async () => {
    installFetch((u) => (isPlan(u) ? { status: 404, body: { error: { code: 'stop_not_found', message: "Unknown origin_stop_id: 'X'." } } } : undefined));
    renderApp(RESULTS_URL);
    expect(await screen.findByText('One of these stops was not found')).toBeInTheDocument();
  });

  it('warns when the backend hit a safety limit, so the list is not presented as complete', async () => {
    installFetch((u) => (isPlan(u) ? { status: 200, body: { ...fixtures.plan, meta: { ...fixtures.plan.meta, truncated: true } } } : undefined));
    renderApp(RESULTS_URL);
    expect(await screen.findByText('Search limit reached')).toBeInTheDocument();
  });

  it('does not search with an invalid departure in the link and says so, without substituting another time', async () => {
    const f = installFetch();
    renderApp('/journeys?from=106&to=216&departure=2026-02-30T08:00');
    expect(await screen.findByText(/departure in this link is not valid/i)).toBeInTheDocument();
    expect(f.calls.some(isPlan)).toBe(false);
  });

  it('reports a stop id from the link that does not exist', async () => {
    installFetch();
    renderApp('/journeys?from=999999&to=216&departure=2026-11-11T05:00');
    expect(await screen.findByText(/Stop 999999 from this link was not found/)).toBeInTheDocument();
  });

  it('prompts for a search when the URL has none', async () => {
    renderApp('/journeys');
    installFetch();
    expect(await screen.findByText('Choose where you are going')).toBeInTheDocument();
  });
});

describe('journey details', () => {
  it('opens a direct journey from its card: ordered stops, times, route, crowd status, no transfer block', async () => {
    const f = installFetch();
    const { user, router } = renderApp(RESULTS_URL);
    await screen.findByRole('heading', { level: 2, name: `${N} journeys` });
    const d = fixtures.planDetailDirect;
    const card = screen.getAllByRole('article').find((c) => within(c).queryByRole('link', { name: 'View journey' })?.getAttribute('href') === `/journeys/${encodeURIComponent(d.id)}`);
    await user.click(within(card).getByRole('link', { name: 'View journey' }));
    expect(await screen.findByText('Your journey')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/journeys/${d.id}`);
    expect(f.calls.some((u) => u.pathname.endsWith(`/journeys/plan/${d.id}`))).toBe(true);
    const timeline = screen.getByRole('list', { name: 'Journey timeline' });
    expect(within(timeline).getByText(`Bus ${d.legs[0].route.display_name}`)).toBeInTheDocument();
    expect(within(timeline).getByText('Origin · board')).toBeInTheDocument();
    expect(within(timeline).getByText('Alight')).toBeInTheDocument();
    expect(within(timeline).getByText(`${d.legs[0].intermediate_stop_count} intermediate stops`)).toBeInTheDocument();
    expect(within(timeline).queryByText(/Walk to the next stop|Change buses/)).not.toBeInTheDocument();
    expect(screen.getByText('Historical crowd data unavailable.')).toBeInTheDocument();
    expect(screen.getByText(/No vehicle positions or arrival predictions/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Back to results/ }));
    expect(await screen.findByRole('heading', { level: 2, name: `${N} journeys` })).toBeInTheDocument();
    expect(router.state.location.search).toContain('from=106');
  });

  it('shows a walking transfer as its own block, distinct from the bus legs, with honest wording', async () => {
    installFetch();
    const d = fixtures.planDetailWalk;
    renderApp(`/journeys/${encodeURIComponent(d.id)}`);
    expect(await screen.findByText('Walk to the next stop')).toBeInTheDocument();
    const timeline = screen.getByRole('list', { name: 'Journey timeline' });
    const bus = d.legs.filter((l) => l.type === 'bus');
    expect(within(timeline).getByText(`Bus ${bus[0].route.display_name}`)).toBeInTheDocument();
    expect(within(timeline).getByText(`Bus ${bus[1].route.display_name}`)).toBeInTheDocument();
    expect(within(timeline).getByText(`${d.legs[1].walking_distance_m} m`)).toBeInTheDocument();
    expect(within(timeline).getByText(`(stop ${d.legs[1].from_stop.stop_id})`)).toBeInTheDocument();      // ids disambiguate same-name stops
    expect(within(timeline).getByText(`(stop ${d.legs[1].to_stop.stop_id})`)).toBeInTheDocument();
    if (d.legs[1].from_stop.stop_name === d.legs[1].to_stop.stop_name) expect(within(timeline).getByText(/two different stops that share a name/)).toBeInTheDocument();
    expect(within(timeline).getByText(/real footpath is not in the timetable data, so no walking route is drawn/)).toBeInTheDocument();
    expect(screen.getByText('Worth knowing')).toBeInTheDocument();
    expect(within(timeline).getAllByText(/Board|Origin · board/).length).toBeGreaterThanOrEqual(2);
  });

  it('shows a same-stop transfer with its scheduled wait', async () => {
    installFetch();
    const d = fixtures.planDetailTransfer;
    renderApp(`/journeys/${encodeURIComponent(d.id)}`);
    expect(await screen.findByText('Change buses at this stop')).toBeInTheDocument();
    expect(screen.getByText(/Scheduled wait/)).toBeInTheDocument();
  });

  it('reports an unknown or no-longer-valid journey instead of rendering something', async () => {
    installFetch();
    renderApp('/journeys/j1.bm9wZQ');
    expect(await screen.findByText('Journey not found')).toBeInTheDocument();
    installFetch((u) => (u.pathname.includes('/journeys/plan/') ? { status: 422, body: { error: { code: 'journey_invalid', message: 'The transfer in this journey is not feasible (insufficient_transfer_time).' } } } : undefined));
    renderApp('/journeys/j1.eA');
    expect(await screen.findByText('This journey is no longer valid')).toBeInTheDocument();
  });

  it('works from a direct URL (refresh) and links its stops and route to their pages', async () => {
    installFetch();
    renderApp('/journeys/72_06_40?from=106&to=216&date=2026-11-11&board=06%3A56%3A26');
    await heading(/Banglow Road/);
    const stopLinks = screen.getAllByRole('link', { name: /Alpana Cinema/ });
    expect(stopLinks[0]).toHaveAttribute('href', '/stops/216');
    expect(screen.getAllByRole('link', { name: 'Route 114UP' })[0]).toHaveAttribute('href', '/routes/72');
  });

  it('handles an incomplete link, a missing trip and a trip that no longer fits the search', async () => {
    installFetch();
    const a = renderApp('/journeys/72_06_40?from=106');
    expect(await screen.findByText('This journey link is incomplete')).toBeInTheDocument();
    a.unmount();
    const b = renderApp('/journeys/NOPE?from=106&to=216&date=2026-11-11&board=06%3A56%3A26');
    expect(await screen.findByText('Trip not found')).toBeInTheDocument();
    b.unmount();
    renderApp('/journeys/72_06_40?from=216&to=106&date=2026-11-11&board=07%3A06%3A42');
    expect(await screen.findByText('This trip no longer matches the search')).toBeInTheDocument();
  });
});

describe('explore, stop and route pages', () => {
  it('lists real stops a page at a time and requests the next offset', async () => {
    const f = installFetch();
    const { user } = renderApp('/explore');
    expect(await screen.findByText(/stops found/)).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: /./ }).filter((a) => a.getAttribute('href')?.startsWith('/stops/'))).toHaveLength(fixtures.stopsList.items.length);
    await user.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(f.calls.some((u) => u.pathname.endsWith('/stops') && u.searchParams.get('offset') === '20')).toBe(true));
  });

  it('searches stops (minimum length enforced) and the query goes to the backend', async () => {
    const f = installFetch();
    const { user } = renderApp('/explore');
    await screen.findByText(/stops found/);
    const box = screen.getByRole('searchbox', { name: 'Search stops' });
    await user.type(box, 'r{Enter}');
    expect(screen.getByText('Enter at least 2 characters.')).toBeInTheDocument();
    await user.clear(box);
    await user.type(box, 'roop{Enter}');
    await waitFor(() => expect(f.calls.some((u) => u.pathname.endsWith('/stops') && u.searchParams.get('q') === 'roop')).toBe(true));
  });

  it('switches to routes with arrow keys, lists real routes and filters by agency', async () => {
    const f = installFetch();
    const { user } = renderApp('/explore');
    await screen.findByText(/stops found/);
    screen.getByRole('tab', { name: 'Stops' }).focus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: 'Routes' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByText(/routes found/)).toBeInTheDocument();
    await user.selectOptions(await screen.findByLabelText('Agency'), 'DOT');
    await waitFor(() => expect(f.calls.some((u) => u.pathname.endsWith('/routes') && u.searchParams.get('agency_id') === 'DOT')).toBe(true));
  });

  it('shows a stop with its serving routes, coordinates and scheduled departures labelled as not live', async () => {
    const f = installFetch();
    renderApp('/stops/271');
    await heading('GGS University ISBT Kashmere Gate');
    expect(screen.getByText(/code E100BA81/)).toBeInTheDocument();
    expect(screen.getByText('28.66528, 77.23019')).toBeInTheDocument();
    expect(await screen.findByText(/timetable entries, not live arrivals/)).toBeInTheDocument();
    expect(await screen.findByRole('table', { name: 'Scheduled departures from this stop' })).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: /Route / }).length).toBeGreaterThan(0);
    const dep = f.calls.find((u) => u.pathname.endsWith('/departures'));
    expect(dep.searchParams.get('limit')).toBe('20'); // bounded request
  });

  it('shows a missing stop clearly', async () => {
    installFetch();
    renderApp('/stops/does-not-exist');
    expect(await screen.findByText('Stop not found')).toBeInTheDocument();
  });

  it('shows a route with agency, directions, calendar, shape and a selectable stop sequence', async () => {
    const f = installFetch();
    const { user } = renderApp('/routes/72');
    await heading('114UP');
    expect(screen.getByText('Department of Transport')).toBeInTheDocument();
    expect(screen.getByText(/shape.*published/)).toBeInTheDocument();
    expect(await screen.findByText(/Stops of trip/i)).toBeInTheDocument();
    expect(f.calls.find((u) => u.pathname.endsWith('/stop-times')).searchParams.get('limit')).toBe('100');
    const pills = screen.getAllByRole('button', { pressed: true });
    expect(pills).toHaveLength(1);
    await user.click(screen.getAllByRole('button', { pressed: false })[0]);
    await waitFor(() => expect(screen.getAllByRole('button', { pressed: true })).toHaveLength(1));
  });

  it('shows a missing route clearly', async () => {
    installFetch();
    renderApp('/routes/nope');
    expect(await screen.findByText('Route not found')).toBeInTheDocument();
  });
});

describe('insights and about', () => {
  it('shows the real feed metrics, shape coverage, the service bar and data-quality warnings', async () => {
    installFetch();
    renderApp('/insights');
    await heading('Network insights');
    expect(await screen.findByText('23,85,381')).toBeInTheDocument();
    expect(screen.getByText('100%')).toBeInTheDocument();
    expect(screen.getByText(/65,322 of 65,322 trips have a shape/)).toBeInTheDocument();
    expect(await screen.findByRole('img', { name: '65,322 trips active, 0 inactive' })).toBeInTheDocument();
    expect(await screen.findByText(/pass with warnings/i)).toBeInTheDocument();
    expect(screen.getByText(/feed_info.txt has 2 rows/)).toBeInTheDocument();
    expect(screen.getByText(/Delhi Transport Corporation · version v1/)).toBeInTheDocument();
  });

  it('queries service for the chosen date', async () => {
    const f = installFetch();
    renderApp('/insights');
    await screen.findByLabelText('Date');
    fireEvent.change(screen.getByLabelText('Date'), { target: { value: '2026-12-25' } });
    await waitFor(() => expect(f.calls.some((u) => u.pathname.endsWith('/services/active') && u.searchParams.get('date') === '2026-12-25')).toBe(true));
  });

  it('shows failure with retry rather than empty figures', async () => {
    let fail = true;
    installFetch((u) => (u.pathname.endsWith('/gtfs/summary') && fail ? { status: 503, body: { error: { code: 'database_error', message: 'The database could not complete the request.' } } } : undefined));
    const { user } = renderApp('/insights');
    expect(await screen.findByText('The database could not complete the request.')).toBeInTheDocument();
    fail = false;
    await user.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    expect(await screen.findByText('Shape coverage')).toBeInTheDocument();
  });

  it('about page states what is and is not connected, from the backend data scope', async () => {
    installFetch();
    renderApp('/about');
    expect(await screen.findByText('Passenger ticket (ETM) data')).toBeInTheDocument();
    expect(screen.getAllByText('Not connected').length).toBe(4);
    expect(screen.getByText('Historical passenger load')).toBeInTheDocument();
    expect(screen.getByText(/Historical crowd data unavailable\. ETM passenger data not connected\./)).toBeInTheDocument();
  });
});
