import { Link } from 'react-router-dom';
import { describeSegment } from '../../lib/crowd.js';
import { legColor } from '../../lib/geo.js';
import { formatSeconds } from '../../lib/plan.js';
import { clockOf, dayDelta } from '../../lib/time.js';
import { RouteBadge } from '../../ui/Badges.jsx';
import Icon from '../../ui/Icon.jsx';

/**
 * Ordered itinerary of a planned journey DETAIL: bus legs (with every stop) and the transfers between them.
 * Bus leg, walk and wait are visibly different blocks. Selecting a leg (button on its header) is lifted to the page,
 * which highlights that leg on the map. `serviceDate` is only used to mark times that fall on the next calendar day.
 */
export default function ItineraryTimeline({ legs, serviceDate, selectedLeg, onSelectLeg, activeStopId, onActiveStop }) {
  let busIndex = -1;
  return (
    <ol className="itinerary" aria-label="Journey timeline">
      {legs.map((leg, i) => {
        if (leg.type === 'transfer') return <li key={`t${i}`} className="itinerary__item"><TransferBlock leg={leg} /></li>;
        busIndex += 1;
        const idx = busIndex;
        return (
          <li key={`${leg.trip_id}-${i}`} className="itinerary__item">
            <BusBlock leg={leg} index={idx} serviceDate={serviceDate} selected={selectedLeg === idx} onSelect={() => onSelectLeg?.(selectedLeg === idx ? null : idx)}
              activeStopId={activeStopId} onActiveStop={onActiveStop} />
          </li>
        );
      })}
    </ol>
  );
}

function BusBlock({ leg, index, serviceDate, selected, onSelect, activeStopId, onActiveStop }) {
  const stops = leg.stops ?? [];
  const middle = stops.slice(1, -1);
  const geo = leg.geometry?.status;
  return (
    <div className={`leg leg--bus${selected ? ' leg--selected' : ''}`} style={{ '--leg-color': legColor(index) }} data-leg-index={index}>
      <button type="button" className="leg__head" aria-pressed={selected} onClick={onSelect}>
        <span className="leg__swatch" aria-hidden="true" />
        <RouteBadge id={leg.route.route_id} name={leg.route.display_name} to={null} />
        <span className="leg__title">
          <strong>Bus {leg.route.display_name}</strong>
          <span className="muted tnum">{formatSeconds(leg.in_vehicle_s)} on board · {leg.intermediate_stop_count} stop{leg.intermediate_stop_count === 1 ? '' : 's'} between</span>
        </span>
        <span className="leg__hint" aria-hidden="true">{selected ? 'Showing on map' : 'Show on map'}</span>
      </button>
      <div className="leg__stops">
        <Stop kind="board" label={index === 0 ? 'Origin · board' : 'Board'} stop={stops[0]} serviceDate={serviceDate} timeKey="departure" activeStopId={activeStopId} onActiveStop={onActiveStop} />
        {middle.length > 0 && (
          <details className="timeline__middle">
            <summary>{middle.length} intermediate stop{middle.length === 1 ? '' : 's'}</summary>
            <ol>{middle.map((s) => <Stop key={`${s.stop_id}-${s.stop_sequence}`} kind="mid" stop={s} serviceDate={serviceDate} timeKey="arrival" activeStopId={activeStopId} onActiveStop={onActiveStop} />)}</ol>
          </details>
        )}
        <Stop kind="alight" label="Alight" stop={stops[stops.length - 1]} serviceDate={serviceDate} timeKey="arrival" activeStopId={activeStopId} onActiveStop={onActiveStop} />
        <SegmentCrowdList leg={leg} />
        <p className="leg__route-link"><Link to={`/routes/${encodeURIComponent(leg.route.route_id)}`}>Route {leg.route.display_name}: all stops and trips</Link></p>
      </div>
      {geo && geo !== 'ok' && geo !== 'not_requested' && <p className="leg__geo muted" role="note">Route path not available for this bus, so no line is drawn on the map. The stops above are correct.</p>}
    </div>
  );
}

function TransferBlock({ leg }) {
  const walk = leg.kind === 'walk';
  return (
    <div className={`leg leg--transfer leg--${walk ? 'walk' : 'change'}`}>
      <p className="leg__transfer-title"><Icon name={walk ? 'walk' : 'swap'} size={18} /><strong>{walk ? 'Walk to the next stop' : 'Change buses at this stop'}</strong></p>
      {walk ? (
        <p>From <StopLink stop={leg.from_stop} /> to <StopLink stop={leg.to_stop} />: about <strong className="tnum">{leg.walking_distance_m} m</strong>, roughly <span className="tnum">{formatSeconds(leg.walking_duration_s)}</span>.
          <span className="muted"> Estimated from the stops’ coordinates; the real footpath is not in the timetable data, so no walking route is drawn.</span></p>
      ) : (
        <p>Stay at <StopLink stop={leg.from_stop} /> and board the next bus.</p>
      )}
      {walk && leg.from_stop.stop_name === leg.to_stop.stop_name && <p className="muted">These are two different stops that share a name; they are about {leg.walking_distance_m} m apart.</p>}
      <p className="tnum"><Icon name="clock" size={16} /> Scheduled wait <strong>{formatSeconds(leg.wait_duration_s)}</strong> · connection {formatSeconds(leg.duration_s)} in total{leg.slack_s < 300 ? ' · tight' : ''}</p>
    </div>
  );
}

/** A stop link that always carries the stop id: two different stops can share a name, and a transfer must never read as "X to X". */
function StopLink({ stop }) {
  return <><Link to={`/stops/${encodeURIComponent(stop.stop_id)}`}>{stop.stop_name}</Link> <span className="muted tnum">(stop {stop.stop_id})</span></>;
}

function Stop({ kind, label, stop, serviceDate, timeKey, activeStopId, onActiveStop }) {
  const Tag = kind === 'mid' ? 'li' : 'div';
  const active = activeStopId != null && activeStopId === stop.stop_id;
  const on = onActiveStop ? { onMouseEnter: () => onActiveStop(stop.stop_id), onMouseLeave: () => onActiveStop(null), onFocus: () => onActiveStop(stop.stop_id), onBlur: () => onActiveStop(null) } : {};
  const iso = stop[timeKey];
  const offset = dayDelta(serviceDate, iso);
  return (
    <Tag className={`tl-stop tl-stop--${kind}${active ? ' tl-stop--active' : ''}`} data-stop-id={stop.stop_id} {...on}>
      <span className="tl-stop__time tnum">{clockOf(iso)}{offset > 0 ? <sup title="The day after the service date">+{offset}</sup> : null}</span>
      <span className="tl-stop__dot" aria-hidden="true" />
      <span className="tl-stop__name">
        {label && <span className="tl-stop__label">{label}</span>}
        <Link to={`/stops/${encodeURIComponent(stop.stop_id)}`}>{stop.stop_name}</Link>
      </span>
    </Tag>
  );
}

/** Crowd per directed stop pair of one leg: each row states its own data kind and sample count. Never a route-wide value. */
function SegmentCrowdList({ leg }) {
  const segs = leg.crowd?.segments;
  if (!segs?.length) return leg.crowd?.status === 'unavailable' ? <p className="leg__crowd muted">Crowd: no data for this bus ({leg.crowd.reason}).</p> : null;
  const names = Object.fromEntries((leg.stops ?? []).map((s) => [s.stop_sequence, s.stop_name]));
  return (
    <details className="leg__crowd" open={leg.crowd.status !== 'unavailable'}>
      <summary>Crowd by segment ({leg.crowd.segments_available} of {leg.crowd.segments_total} with data)</summary>
      <ol className="crowd-segments">
        {segs.map((seg) => {
          const d = describeSegment(seg);
          return (
            <li key={seg.from_sequence} className={`crowd-seg${d.available ? '' : ' crowd-seg--none'}`} data-kind={seg.kind}>
              <span className="crowd-seg__swatch" aria-hidden="true" style={{ background: d.color }} />
              <span className="crowd-seg__path">{names[seg.from_sequence] ?? seg.from_stop_id} <span aria-hidden="true">→</span><span className="sr-only"> to </span> {names[seg.to_sequence] ?? seg.to_stop_id}</span>
              <span className="crowd-seg__level"><strong>{d.level?.glyph ? <span aria-hidden="true">{d.level.glyph} </span> : null}{d.title}</strong> <span className="muted">{d.detail}</span></span>
              {d.available && d.explanation && <span className="crowd-seg__why muted">{d.explanation}</span>}
            </li>
          );
        })}
      </ol>
    </details>
  );
}
