import { describeCrowd } from '../../lib/crowd.js';
import Icon from '../../ui/Icon.jsx';

/** The one place a journey's crowd state is rendered. Compact for cards, full for details. */
export default function CrowdStatus({ crowd, variant = 'compact' }) {
  const c = describeCrowd(crowd);
  if (!c.available) {
    return (
      <div className={`crowd-status crowd-status--${variant}`}>
        <Icon name="info" size={16} />
        <div>
          <strong>{c.title}</strong>
          {variant === 'full' ? <p>{c.detail} Crowd levels will appear here once verified passenger data is connected. Until then, nothing on this page implies how full a bus is.</p> : <span> {c.detail}</span>}
        </div>
      </div>
    );
  }
  return (
    <div className={`crowd-status crowd-status--${variant} crowd-status--available`} data-level={crowd.highest_category ?? 'counts'}>
      <Icon name="info" size={16} />
      <div>
        {c.synthetic && <p className="crowd-synthetic" role="note"><strong>Synthetic test data</strong>: not real passenger observations.</p>}
        <strong>{c.level && <span className="crowd-glyph" aria-hidden="true" style={{ color: c.level.color }}>{c.level.glyph} </span>}{c.title}</strong>
        <span> {c.detail}</span>
        {variant === 'full' && <p className="muted">Based on past passenger records for the same stops, weekday and time of day. This is not a live count. Segments without enough records are marked “No data” and are not estimated.</p>}
      </div>
    </div>
  );
}
