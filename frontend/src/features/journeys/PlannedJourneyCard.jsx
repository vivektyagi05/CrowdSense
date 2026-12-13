import { Link } from 'react-router-dom';
import { busLegs, durationMinutes, formatSeconds, labelsOf, plannedJourneyPath, summarize, transferLegs } from '../../lib/plan.js';
import { clockOf, dayDelta, formatDuration } from '../../lib/time.js';
import { RouteBadge, StatusBadge } from '../../ui/Badges.jsx';
import Icon from '../../ui/Icon.jsx';
import CrowdStatus from './CrowdStatus.jsx';

/** One planned journey as a scannable card: times, the chain of buses (with the walk between them), and honest facts. */
export default function PlannedJourneyCard({ journey, searchDate, compared, onToggleCompare, compareDisabled }) {
  const next = dayDelta(searchDate, journey.arrival);
  const m = journey.metrics;
  const buses = busLegs(journey);
  const transfers = transferLegs(journey);
  const labels = labelsOf(journey);
  return (
    <article className="journey-card" aria-label={`Journey departing ${clockOf(journey.departure)}: ${summarize(journey)}`}>
      <div className="journey-card__times">
        <p className="journey-card__clock tnum">
          <time dateTime={journey.departure}>{clockOf(journey.departure)}</time>
          <Icon name="chevron" size={16} />
          <time dateTime={journey.arrival}>{clockOf(journey.arrival)}</time>
          {next > 0 && <span className="journey-card__next-day">+{next} day</span>}
        </p>
        <p className="journey-card__duration tnum">{formatDuration(durationMinutes(journey))}</p>
      </div>
      <div className="journey-card__body">
        {labels.length > 0 && <p className="journey-card__labels">{labels.map((l) => <StatusBadge key={l} tone="info">{l}</StatusBadge>)}</p>}
        <ol className="journey-chain" aria-label="Buses on this journey">
          {buses.map((leg, i) => (
            <li key={`${leg.trip_id}-${i}`} className="journey-chain__item">
              <RouteBadge id={leg.route.route_id} name={leg.route.display_name} to={null} />
              <span className="journey-card__path">{leg.board.stop_name} <span aria-hidden="true">→</span><span className="sr-only"> to </span> {leg.alight.stop_name}</span>
              {transfers[i] && (
                <span className="journey-chain__transfer" data-kind={transfers[i].kind}>
                  <Icon name={transfers[i].kind === 'walk' ? 'walk' : 'swap'} size={14} />
                  {transfers[i].kind === 'walk' ? `Walk about ${transfers[i].walking_distance_m} m, then change` : `Change at ${transfers[i].from_stop.stop_name}`}
                </span>
              )}
            </li>
          ))}
        </ol>
        <p className="journey-card__facts">
          <StatusBadge tone={m.transfers === 0 ? 'success' : 'neutral'}>{m.transfers === 0 ? 'Direct' : `${m.transfers} transfer${m.transfers === 1 ? '' : 's'}`}</StatusBadge>
          {m.walking_m > 0 && <span className="tnum">~{m.walking_m} m walking</span>}
          {m.waiting_s > 0 && <span className="tnum">{formatSeconds(m.waiting_s)} waiting</span>}
          <span className="tnum">{formatSeconds(m.in_vehicle_s)} on board</span>
          <span>Scheduled</span>
        </p>
        {journey.warnings?.length > 0 && <p className="journey-card__warn"><Icon name="alert" size={14} />{journey.warnings[0]}{journey.warnings.length > 1 ? ` (+${journey.warnings.length - 1} more)` : ''}</p>}
        <CrowdStatus crowd={journey.crowd} />
      </div>
      <div className="journey-card__actions">
        <Link className="btn btn--primary btn--sm" to={plannedJourneyPath(journey)} state={{ fromResults: true }}>View journey</Link>
        <label className="check">
          <input type="checkbox" checked={compared} disabled={compareDisabled && !compared} onChange={() => onToggleCompare(journey.id)} />
          <span>Compare</span>
        </label>
      </div>
    </article>
  );
}
