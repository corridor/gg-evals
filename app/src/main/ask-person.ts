import { BrowserWindow, dialog } from 'electron';
import type { Outcome } from '../shared/api';

let asking = false;

/** What a request gets while the person is being asked about another. */
export const ASKING = {
  ok: false,
  reason: 'busy',
  error: 'gg-eval is already asking you something. Answer that first.',
} as const satisfies Outcome<never>;

/**
 * Asks the person, in the system's own dialog, which nothing in the page can answer or cover. Cancel is what Enter and
 * Escape choose. One question at a time, so that a second request can't pile another on it or take its answer: that
 * gets null.
 */
export async function askPerson(question: {
  message: string;
  detail: string;
  yes: string;
}): Promise<boolean | null> {
  if (asking) return null;
  asking = true;
  try {
    const options = {
      type: 'warning' as const,
      message: question.message,
      detail: question.detail,
      buttons: [question.yes, 'Cancel'],
      defaultId: 1,
      cancelId: 1,
      noLink: true,
    };
    const window = BrowserWindow.getFocusedWindow();
    const { response } = window
      ? await dialog.showMessageBox(window, options)
      : await dialog.showMessageBox(options);
    return response === 0;
  } finally {
    asking = false;
  }
}
