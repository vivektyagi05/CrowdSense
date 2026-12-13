import { Link } from 'react-router-dom';
import { busLegs, durationMinutes, formatSeconds, plannedJourneyPath } from '../../lib/plan.js';
import { clockOf, formatDuration } from '../../lib/time.js';
import { RouteBadge } from '../../ui/Badges.jsx';

/** Side-by-side comparison of up to three planned journeys. The best value of each numeric row is marked. */
export default function PlannedCompareTable({ journeys }) {
  const min = (f) => Math.min(...journeys.map(f));
  const rows = [
    { label: 'Departs', value: (j) => clockOf(j.departure) },
    { label: 'Arrives', value: (j) => clockOf(j.arrival) },
    { label: 'Duration', value: (j) => formatDuration(durationMinutes(j)), best: (j) => j.metrics.duration_s === min((x) => x.metrics.duration_s) },
    { label: 'Transfers', value: (j) => (j.metrics.transfers === 0 ? 'Direct' : j.metrics.transfers), best: (j) => j.metrics.transfers === min((x) => x.metrics.transfers) },
    { label: 'Walking', value: (j) => (j.metrics.walking_m ? `~${j.metrics.walking_m} m` : 'None'), best: (j) => j.metrics.walking_m === min((x) => x.metrics.walking_m) },
    { label: 'Waiting', value: (j) => formatSeconds(j.metrics.waiting_s) || '0 min', best: (j) => j.metrics.waiting_s === min((x) => x.metrics.waiting_s) },
    { label: 'On board', value: (j) => formatSeconds(j.metrics.in_vehicle_s) },
    { label: 'Crowd', value: () => 'Data unavailable' },
  ];
  const mark = (row, j) => row.best && journeys.length > 1 && row.best(j);
  return (
    <div className="table-scroll">
      <table className="compare">
        <caption className="sr-only">Comparison of selected journeys</caption>
        <thead>
          <tr>
            <th scope="col"><span className="sr-only">Measure</span></th>
            {journeys.map((j) => <th scope="col" key={j.id}>{busLegs(j).map((l) => <RouteBadge key={l.trip_id} id={l.route.route_id} name={l.route.display_name} to={null} />)}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.label}>
              <th scope="row">{row.label}</th>
              {journeys.map((j) => <td key={j.id} className={`tnum ${mark(row, j) ? 'is-best' : ''}`}>{row.value(j)}{mark(row, j) ? <span className="sr-only"> (best)</span> : null}</td>)}
            </tr>
          ))}
          <tr><th scope="row">Details</th>{journeys.map((j) => <td key={j.id}><Link to={plannedJourneyPath(j)}>Open journey</Link></td>)}</tr>
        </tbody>
      </table>
    </div>
  );
}
