import React, { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';
import { AnswerView, MessageList } from './AnswerView';
import { Composer } from './Composer';
import { ThemeToggle } from './ThemeToggle';
import { useAsk } from '../hooks/useConversations';

const answer = {
  content: 'Supported answer',
  structured: { found: true, summary: 'A grounded summary.', points: [{ heading: 'Finding', detail: 'Evidence is here.', source_ids: [1] }] },
  citations: [{ source_id: 1, citation: 'Report', page_number: 2, content: 'Source excerpt.' }],
};

describe('answer rendering', () => {
  it('renders structured points and opens a citation source', async () => {
    const user = userEvent.setup();
    render(<AnswerView message={answer} />);
    expect(screen.getByText('A grounded summary.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Show source Report · p.2' }));
    expect(screen.getByText('Source excerpt.')).toBeVisible();
    expect(document.querySelector('.source-card')).toHaveAttribute('open');
  });

  it('falls back to plain text for older messages without structured data', () => {
    render(<AnswerView message={{ content: 'Older answer with <b>literal text</b>' }} />);
    expect(screen.getByText('Older answer with <b>literal text</b>')).toBeInTheDocument();
    expect(document.querySelector('b')).not.toBeInTheDocument();
  });

  it('does not render hostile strings as HTML', () => {
    const hostile = '<img src=x onerror="alert(1)">';
    render(<AnswerView message={{ content: hostile }} />);
    expect(screen.getByText(hostile)).toBeInTheDocument();
    expect(document.querySelector('img')).not.toBeInTheDocument();
  });

  it('gracefully ignores missing or malformed source references', () => {
    render(<AnswerView message={{
      structured: { found: true, summary: 'Safe summary', points: [null, { heading: 'No source', detail: 'Safe', source_ids: ['bad'] }] },
      citations: [null, { source_id: 'bad', content: null }],
    }} />);
    expect(screen.getByText('Safe summary')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Show source/ })).not.toBeInTheDocument();
  });

  it('shows retry control with the original failed question', async () => {
    const retry = vi.fn();
    render(<MessageList messages={[{ role: 'assistant', failed: true, error: 'Temporary failure', retry: { question: 'same question', idempotencyKey: 'same-key' } }]} onRetry={retry} />);
    await userEvent.click(screen.getByRole('button', { name: 'Retry question' }));
    expect(retry).toHaveBeenCalledWith(expect.objectContaining({ question: 'same question', idempotencyKey: 'same-key' }));
  });

  it('has no automated axe violations for a cited answer', async () => {
    const { container } = render(<AnswerView message={answer} />);
    const results = await axe.run(container, { rules: { region: { enabled: false }, 'color-contrast': { enabled: false } } });
    expect(results.violations).toEqual([]);
  });

  it('offers system, light, and dark theme settings', async () => {
    const user = userEvent.setup();
    const change = vi.fn();
    render(<ThemeToggle value="system" onChange={change} />);
    await user.selectOptions(screen.getByRole('combobox', { name: 'Theme' }), 'dark');
    expect(change).toHaveBeenCalledWith('dark');
    expect(screen.getByRole('option', { name: 'Light' })).toBeInTheDocument();
  });
});

function ControlledComposer({ onSubmit, initialValue = '' }) {
  const [value, setValue] = useState(initialValue);
  return <Composer value={value} onChange={setValue} onSubmit={onSubmit} onUpload={vi.fn()} />;
}

describe('composer and ask hook', () => {
  it('submits on Enter and preserves Shift+Enter as a newline', async () => {
    const user = userEvent.setup();
    const submit = vi.fn();
    render(<ControlledComposer onSubmit={submit} />);
    const input = screen.getByRole('textbox', { name: 'Question' });
    await user.type(input, 'first line{Shift>}{Enter}{/Shift}second line');
    expect(input).toHaveValue('first line\nsecond line');
    await user.keyboard('{Enter}');
    expect(submit).toHaveBeenCalledWith('first line\nsecond line');
  });

  it('blocks duplicate in-flight ask submissions', async () => {
    const pending = [];
    global.fetch = vi.fn(() => new Promise((resolve) => pending.push(resolve)));
    const { result } = renderHook(() => useAsk());
    const payload = { question: 'one question', conversationId: null, documentIds: [], idempotencyKey: 'stable-key-01' };
    let first; let second;
    await act(async () => {
      first = result.current.ask(payload);
      second = await result.current.ask(payload);
    });
    expect(global.fetch).toHaveBeenCalledTimes(1);
    expect(second).toBeNull();
    await act(async () => {
      pending[0]({ ok: true, status: 200, headers: new Headers(), json: async () => ({ answer: 'ok' }) });
      await first;
    });
    expect(result.current.loading).toBe(false);
    global.fetch = vi.fn();
  });

  it('aborts an in-flight ask and ignores its stale response', async () => {
    let finish;
    global.fetch = vi.fn((_path, options) => {
      return new Promise((resolve) => {
        finish = resolve;
        expect(options.signal.aborted).toBe(false);
      });
    });
    const { result } = renderHook(() => useAsk());
    const payload = { question: 'cancel this', conversationId: null, documentIds: [], idempotencyKey: 'cancel-key-01' };
    let pending;
    await act(async () => { pending = result.current.ask(payload); });
    const signal = global.fetch.mock.calls[0][1].signal;
    act(() => result.current.cancel());
    expect(signal.aborted).toBe(true);
    await act(async () => {
      finish({ ok: true, status: 200, headers: new Headers(), json: async () => ({ answer: 'stale' }) });
      await expect(pending).resolves.toBeNull();
    });
    expect(result.current.loading).toBe(false);
  });

  it('exposes keyboard focusable composer controls', async () => {
    const user = userEvent.setup();
    render(<ControlledComposer onSubmit={vi.fn()} initialValue="ready to send" />);
    await user.tab();
    expect(screen.getByRole('button', { name: 'Upload document' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('textbox', { name: 'Question' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Send question' })).toHaveFocus();
  });
});

