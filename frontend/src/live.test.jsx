// Live integration test: drives the real UI against the REAL backend and the REAL Delhi GTFS database.
// Skipped unless CROWDSENSE_LIVE_API is set (e.g. http://127.0.0.1:8000/api/v1). This runs in jsdom, not a browser.
import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderApp } from './test/harness.jsx';

const live = process.env.CROWDSENSE_LIVE_API;
describe.skipIf(!live)('live backend', () => {
  it('home -> stop search -> real journeys -> details -> route -> stop', async () => {
    const { user } = renderApp('/');
    await screen.findByRole('heading', { level: 1, name: 'Know the crowd before you board.' });
    expect(await screen.findByText('6,812')).toBeInTheDocument();
    const pick = async (label, text) => {
      await user.type(screen.getByRole('combobox', { name: label }), text);
      const list = await screen.findByRole('listbox', {}, { timeout: 5000 });
      return user.click(within(list).getAllByRole('option').find((o) => o.textContent.includes(label === 'From' ? 'Stop 106 ' : 'Stop 216 ')));
    };
    await pick('From', 'banglow road');
    await pick('To', 'alpana');
    const day = '2026-11-11'; // a date inside the feed calendar
    const { fireEvent } = await import('@testing-library/react');
    fireEvent.change(screen.getByLabelText('Depart after: date'), { target: { value: day } });
    fireEvent.change(screen.getByLabelText('Depart after: time'), { target: { value: '05:00' } });
    await user.click(screen.getByRole('button', { name: /Search journeys/ }));
    expect(await screen.findByRole('heading', { level: 2, name: /^\d+ journeys?$/ }, { timeout: 15000 })).toBeInTheDocument();
    // The planner returns direct AND one-transfer journeys; the real direct 114UP trip (06:56 -> 07:06) must be among them.
    const direct = screen.getAllByRole('article').find((c) => within(c).queryByText('06:56') && within(c).queryByText('114UP'));
    expect(direct).toBeTruthy();
    expect(within(direct).getByText('Direct')).toBeInTheDocument();
    expect(screen.getAllByRole('article').some((c) => within(c).queryByText('1 transfer'))).toBe(true);
    await user.click(within(direct).getByRole('link', { name: 'View journey' }));
    expect((await screen.findAllByText('Bus 114UP', {}, { timeout: 15000 })).length).toBeGreaterThan(0);   // timeline leg + map legend
    expect(screen.getByText('7 intermediate stops')).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: /Route 114UP: all stops and trips/ }));
    expect(await screen.findByRole('heading', { level: 1, name: '114UP' }, { timeout: 15000 })).toBeInTheDocument();
    expect(await screen.findByText(/Stops of trip/i, {}, { timeout: 15000 })).toBeInTheDocument();
  }, 60000);
});
