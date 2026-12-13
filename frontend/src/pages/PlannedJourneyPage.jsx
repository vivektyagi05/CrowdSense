import { useMemo, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { getPlannedJourney } from '../api/endpoints.js';
import CrowdStatus from '../features/journeys/CrowdStatus.jsx';
import ItineraryTimeline from '../features/journeys/ItineraryTimeline.jsx';
import BottomSheet from '../features/map/BottomSheet.jsx';
import LazyMapView from '../features/map/LazyMapView.jsx';
import { useAsync } from '../hooks/useAsync.js';
import { CROWD_LEVELS, CROWD_NO_DATA_COLOR } from '../lib/crowd.js';
import { journeyMapData, legColor } from '../lib/geo.js';
import { busLegs, durationMinutes, formatSeconds } from '../lib/plan.js';
import { clockOf, dayDelta, formatDateLong, formatDuration } from '../lib/time.js';
import { usePageTitle } from '../lib/title.js';
import { RouteBadge, StatusBadge } from '../ui/Badges.jsx';
import Button from '../ui/Button.jsx';
import { EmptyState, ErrorState, Notice, Skeleton } from '../ui/States.jsx';
import Stat from '../ui/Stat.jsx';

/** Journey detail for a Phase 5 planned journey (id `j1.…`). The backend re-validates the id on every open. */
export default function PlannedJourneyPage() {
  const { tripId: journeyId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  usePageTitle('Journey details');
  const data = useAsync(`pj:${journeyId}`, (signal) => getPlannedJourney(journeyId, { signal }));
  const back = () => (location.state?.fromResults ? navigate(-1) : navigate('/'));
  const status = data.error?.status;
  return (
    <div className="container page">
      <p><button type="button" className="link-btn" onClick={back}>← Back to results</button></p>
      {data.status === 'loading' && <Skeleton lines={8} label="Loading journey" />}
      {data.status === 'failed' && (status === 400 || status === 404 || status === 422
        ? <EmptyState title={status === 422 ? 'This journey is no longer valid' : 'Journey not found'} action={<Button to="/">Plan a journey</Button>}>{data.error.message} Search again to get a current journey.</EmptyState>
        : <ErrorState title="Could not load this journey" error={data.error} onRetry={data.retry} />)}
      {data.status === 'ready' && <Detail journey={data.data} />}
    </div>
  );
}

function Detail({ journey }) {
  const [selectedLeg, setSelectedLeg] = useState(null);
  const [active, setActive] = useState(null);
  const [view, setView] = useState('list');          // phones only: 'list' (itinerary) or 'map'; larger screens show both
  const buses = busLegs(journey);
  const hasCrowd = journey.crowd?.status === 'AVAILABLE' || journey.crowd?.status === 'PARTIAL';
  const [crowdOn, setCrowdOn] = useState(true);
  const showCrowd = hasCrowd && crowdOn;
  const mapData = useMemo(() => journeyMapData(journey, selectedLeg, { crowd: showCrowd }), [journey, selectedLeg, showCrowd]);
  const crowdDrawn = (mapData.crowdLines?.features.length ?? 0) > 0;
  const fallbackStops = useMemo(() => buses.flatMap((l) => (l.stops ?? []).map((s) => ({ id: `${s.stop_id}-${s.stop_sequence}`, name: s.stop_name, href: `/stops/${encodeURIComponent(s.stop_id)}` }))), [buses]);
  const m = journey.metrics;
  const arrNext = dayDelta(journey.service_date, journey.arrival);
  const activeStop = active ? buses.flatMap((l) => l.stops ?? []).find((s) => s.stop_id === active) : null;
  const isPhone = () => typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 767px)').matches;
  const selectLeg = (idx) => { setSelectedLeg(idx); if (idx != null && isPhone()) setView('map'); };
  const selectFromMap = (stopId) => {
    setActive(stopId);
    const idx = buses.findIndex((l) => (l.stops ?? []).some((s) => s.stop_id === stopId));
    if (idx >= 0 && buses.length > 1) setSelectedLeg(idx);
  };
  return (
    <>
      <div className="page-head">
        <h1>{journey.origin.stop_name} <span className="page-head__to">to</span> {journey.destination.stop_name}</h1>
        <p className="muted">Scheduled journey on {formatDateLong(journey.service_date)} (Delhi time). Times come from the static timetable; they are not live arrivals.</p>
      </div>
      <div className="view-switch" role="group" aria-label="Show itinerary or map">
        <button type="button" aria-pressed={view === 'list'} onClick={() => setView('list')}>Itinerary</button>
        <button type="button" aria-pressed={view === 'map'} onClick={() => setView('map')}>Map</button>
      </div>
      <div className="map-layout map-layout--planned" data-view={view}>
        <div className="map-layout__map">
          <LazyMapView label={`Map of the journey from ${journey.origin.stop_name} to ${journey.destination.stop_name}`} data={mapData} fallbackStops={fallbackStops} selectedStopId={active} onSelectStop={selectFromMap} />
          <ul className="map-legend" aria-label="Map legend">
            {!crowdDrawn && buses.map((l, i) => <li key={l.trip_id}><span className="map-legend__swatch" style={{ background: legColor(i) }} aria-hidden="true" />Bus {l.route.display_name}</li>)}
            {crowdDrawn && Object.entries(CROWD_LEVELS).map(([k, v]) => <li key={k}><span className="map-legend__swatch" style={{ background: v.color }} aria-hidden="true" />{v.label} <span aria-hidden="true">{v.glyph}</span></li>)}
            {crowdDrawn && <li><span className="map-legend__swatch" style={{ background: CROWD_NO_DATA_COLOR }} aria-hidden="true" />No crowd data</li>}
            {buses.length > 1 && <li><span className="map-legend__dot map-legend__dot--transfer" aria-hidden="true" />Transfer stop</li>}
          </ul>
          {hasCrowd && <p className="map-geo-note"><label className="check"><input type="checkbox" checked={crowdOn} onChange={() => setCrowdOn((v) => !v)} /><span>Colour the route by historical crowd level</span></label></p>}
          {crowdDrawn && <p className="muted map-geo-note" role="note">Colours show historical levels per stop-to-stop segment, not live crowding. Grey means no crowd data.{journey.crowd?.synthetic ? ' SYNTHETIC test data.' : ''}</p>}
          {mapData.message && <p className="map-geo-note" role="status">{mapData.message}</p>}
          {mapData.lines.features.length > 0 && <p className="muted map-geo-note" style={{ color: 'inherit', background: 'transparent', padding: 0 }}>Bus paths are drawn from the published GTFS shapes{journey.geometry_status === 'partial' ? ' (not available for every bus)' : ''}. {m.walking_m > 0 ? 'The walk between transfer stops is not drawn: no footpath data exists.' : ''}</p>}
          {activeStop && <p className="stop-callout"><span className="stop-callout__name">{activeStop.stop_name}</span><Link to={`/stops/${encodeURIComponent(activeStop.stop_id)}`}>Open stop page</Link></p>}
        </div>
        <BottomSheet title={`${buses.map((l) => l.route.display_name).join(' + ')} · ${clockOf(journey.departure)} → ${clockOf(journey.arrival)}`}>
          <section className="summary" aria-label="Journey summary">
            <dl className="stat-grid">
              <Stat label="Departs" value={clockOf(journey.departure)} />
              <Stat label="Arrives" value={<>{clockOf(journey.arrival)}{arrNext ? <sup>+{arrNext}</sup> : null}</>} />
              <Stat label="Duration" value={formatDuration(durationMinutes(journey))} />
              <Stat label="Transfers" value={String(m.transfers)} note={m.transfers === 0 ? 'direct' : undefined} />
              {m.walking_m > 0 && <Stat label="Walking" value={`~${m.walking_m} m`} note="estimated" />}
              {m.waiting_s > 0 && <Stat label="Waiting" value={formatSeconds(m.waiting_s)} />}
            </dl>
            <p className="summary__route">{buses.map((l) => <RouteBadge key={l.trip_id} id={l.route.route_id} name={l.route.display_name} />)} <StatusBadge tone="neutral">Scheduled</StatusBadge></p>
          </section>
          {journey.warnings?.length > 0 && <Notice tone="warning" title="Worth knowing"><ul className="plain-list">{journey.warnings.map((w) => <li key={w}>{w}</li>)}</ul></Notice>}
          <section className="panel" aria-labelledby="tl-title">
            <h2 id="tl-title">Your journey</h2>
            <ItineraryTimeline legs={journey.legs} serviceDate={journey.service_date} selectedLeg={selectedLeg} onSelectLeg={selectLeg} activeStopId={active} onActiveStop={setActive} />
            <p className="muted timeline-note">Walking to the first stop and from the last stop is not included. No vehicle positions or arrival predictions are available.</p>
          </section>
          <section aria-label="Crowd information"><CrowdStatus crowd={journey.crowd} variant="full" /></section>
        </BottomSheet>
      </div>
    </>
  );
}
