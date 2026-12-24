/**
 * Shared steps of the call page's browser specs (ADR 0123 steps 4b and 4c): opening the page
 * through its emailed link, and the made-up devices. `spy` stands in for getUserMedia and
 * enumerateDevices before the page's own script runs, in every browser, with two cameras, two
 * microphones and two speakers, a canvas picture and an oscillator sound; it also records every request for a
 * device, every stream handed out and every sentence the page's live region gets, and plays a
 * refusal of one kind or of both while the other stays healthy.
 */
import { expect, type Page } from '@playwright/test';

import { fixture } from './pages';

export type Plan = { devices: 'real' | 'made-up' | 'none'; refuse?: 'camera' | 'microphone' | 'both'; delay?: number };
export type Spied = { deviceRequests: number; streams: MediaStream[]; statuses: string[]; delay: number };

/**
 * Open the call page in English through its emailed link (the cookie is set on the way). `name` is
 * the seeded booking: `call_page` has no chat, `call_chat_page` (ADR 0123 step 7c) has the chat.
 */
export async function openCallPage(page: Page, name: 'call_page' | 'call_chat_page' = 'call_page'): Promise<void> {
  await page.goto(`${fixture(name)}?lang=en`);
  await expect(page.getByRole('heading', { level: 1, name: 'Your video call' })).toBeVisible();
}

/**
 * Before the page's own script runs: record every request for a device, every stream it returns
 * and every sentence the live region gets, and answer requests as `plan` says.
 */
export async function spy(page: Page, plan: Plan = { devices: 'real' }): Promise<void> {
  await page.addInitScript((what) => {
    const w = window as unknown as { spied: Spied };
    w.spied = { deviceRequests: 0, streams: [], statuses: [], delay: what.delay ?? 0 };
    const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    const listed = [
      { deviceId: 'cam-1', label: 'Camera one', kind: 'videoinput', groupId: 'g' },
      { deviceId: 'cam-2', label: 'Camera two', kind: 'videoinput', groupId: 'g' },
      { deviceId: 'mic-1', label: 'Microphone one', kind: 'audioinput', groupId: 'g' },
      { deviceId: 'mic-2', label: 'Microphone two', kind: 'audioinput', groupId: 'g' },
      { deviceId: 'spk-1', label: 'Speaker one', kind: 'audiooutput', groupId: 'g' },
      { deviceId: 'spk-2', label: 'Speaker two', kind: 'audiooutput', groupId: 'g' },
    ];
    if (what.devices === 'made-up') {
      navigator.mediaDevices.enumerateDevices = async () => listed as unknown as MediaDeviceInfo[];
    }
    const madeUp = (kind: 'video' | 'audio', id: string): MediaStreamTrack => {
      let track: MediaStreamTrack;
      if (kind === 'video') {
        const canvas = document.createElement('canvas');
        canvas.width = 320;
        canvas.height = 180;
        const context = canvas.getContext('2d') as CanvasRenderingContext2D;
        let n = 0;
        setInterval(() => {
          context.fillStyle = `hsl(${(n += 10) % 360} 60% 40%)`;
          context.fillRect(0, 0, 320, 180);
        }, 100);
        track = canvas.captureStream(10).getVideoTracks()[0];
      } else {
        const audio = new AudioContext();
        const oscillator = audio.createOscillator();
        const destination = audio.createMediaStreamDestination();
        oscillator.connect(destination);
        oscillator.start();
        void audio.resume();
        track = destination.stream.getAudioTracks()[0];
      }
      track.getSettings = () => ({ deviceId: id });
      return track;
    };
    const wanted = (value: unknown, fallback: string): string | null => {
      if (!value) return null;
      const exact = (value as { deviceId?: { exact?: string } }).deviceId?.exact;
      return exact ?? fallback;
    };
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      w.spied.deviceRequests += 1;
      const video = wanted(constraints?.video, 'cam-1');
      const audio = wanted(constraints?.audio, 'mic-1');
      if (what.devices === 'none') throw new DOMException('none', 'NotFoundError');
      const refused =
        (video && (what.refuse === 'camera' || what.refuse === 'both')) ||
        (audio && (what.refuse === 'microphone' || what.refuse === 'both'));
      if (refused) throw new DOMException('blocked', 'NotAllowedError');
      if (w.spied.delay) await new Promise((resolve) => setTimeout(resolve, w.spied.delay));
      let stream: MediaStream;
      if (what.devices === 'made-up') {
        const tracks = [video ? madeUp('video', video) : null, audio ? madeUp('audio', audio) : null];
        stream = new MediaStream(tracks.filter((t): t is MediaStreamTrack => t !== null));
      } else {
        stream = await original(constraints);
      }
      w.spied.streams.push(stream);
      return stream;
    };
    document.addEventListener('DOMContentLoaded', () => {
      const status = document.querySelector('[data-call-status]');
      if (status) {
        new MutationObserver(() => {
          if (status.textContent) w.spied.statuses.push(status.textContent);
        }).observe(status, { childList: true, characterData: true, subtree: true });
      }
    });
  }, plan);
}

/**
 * Let the page send sound to any speaker it picks. The made-up speakers of `spy` do not exist,
 * and a browser in a container has no output device at all, so a real browser refuses to route
 * sound to them; the page's own refusal path is a unit of its own (call-page-test-call.spec.ts,
 * release/tests/v1-test-call.spec.ts).
 */
export async function acceptAnySpeaker(page: Page): Promise<void> {
  await page.addInitScript(() => {
    if ('setSinkId' in HTMLMediaElement.prototype) {
      (HTMLMediaElement.prototype as unknown as { setSinkId: () => Promise<void> }).setSinkId = async () => {};
    }
  });
}

export const requests = (page: Page): Promise<number> => page.evaluate(() => (window as unknown as { spied: Spied }).spied.deviceRequests);
export const statuses = (page: Page): Promise<string[]> => page.evaluate(() => (window as unknown as { spied: Spied }).spied.statuses);
/** How many of the tracks the page was given are still live: [video, audio]. */
export const live = (page: Page): Promise<[number, number]> =>
  page.evaluate(() => {
    const tracks = (window as unknown as { spied: Spied }).spied.streams.flatMap((s) => s.getTracks());
    const open = (kind: string): number => tracks.filter((t) => t.kind === kind && t.readyState === 'live').length;
    return [open('video'), open('audio')];
  });
export const level = (page: Page): Promise<number> => page.locator('[data-call-level]').evaluate((el) => (el as HTMLMeterElement).value);

/** The live region has said `text` (it keeps no history of its own, so the spy does). The queue gives each sentence its turn. */
export const said = (page: Page, text: string): Promise<void> =>
  expect.poll(() => statuses(page), { timeout: 20_000 }).toContain(text);

export const begin = (page: Page) => page.getByRole('button', { name: 'Test camera and microphone' });
export const checkHeading = (page: Page) => page.getByRole('heading', { level: 1, name: 'Check picture and sound' });
export const READY = 'Your camera and microphone are ready.';

/** The list of cameras or microphones of the device check (the call's panel has lists of its own). */
export const checkList = (page: Page, label: 'Camera' | 'Microphone') =>
  page.locator('[data-call-state="check"]').getByLabel(label, { exact: true });

/**
 * The browser's own screen picker, as a test can make it (ADR 0123 step 5b). `getDisplayMedia` is
 * stubbed before the page's script runs: `ok` hands out a made-up screen (a canvas stream), `cancel`
 * is the participant closing the picker, `broken` an error of the browser's own, `absent` a browser
 * that cannot capture a screen (a phone). Every request and every `stop()` of a screen track is
 * counted, so a test sees that nothing is captured before a press and that the capture is given back.
 * Firefox does not hand a made-up event on a `MediaStreamTrack` to its listeners: the stub keeps the
 * page's `ended` listeners itself and `endDisplay` calls them, as the browser's own "stop sharing"
 * control would.
 */
export type DisplayMode = 'ok' | 'cancel' | 'broken' | 'absent' | 'held';
export type DisplayLog = { requests: number; stops: number; tracks: number };

export async function stubDisplay(page: Page, mode: DisplayMode = 'ok'): Promise<void> {
  await page.addInitScript((m) => {
    type Held = { mode: string; requests: number; stops: number; ended: EventListener[][]; release: () => void };
    const w = window as unknown as { __display: Held };
    w.__display = { mode: m, requests: 0, stops: 0, ended: [], release: () => {} };
    if (m === 'absent') {
      Object.defineProperty(navigator.mediaDevices, 'getDisplayMedia', { configurable: true, value: undefined });
      return;
    }
    navigator.mediaDevices.getDisplayMedia = async () => {
      w.__display.requests += 1;
      if (w.__display.mode === 'cancel') throw new DOMException('cancelled', 'NotAllowedError');
      if (w.__display.mode === 'broken') throw new DOMException('broken', 'NotReadableError');
      // The picker is open until the test lets it answer (a share that is still starting).
      if (w.__display.mode === 'held') await new Promise<void>((resolve) => (w.__display.release = resolve));
      const canvas = document.createElement('canvas');
      canvas.width = 320;
      canvas.height = 180;
      const context = canvas.getContext('2d') as CanvasRenderingContext2D;
      context.fillStyle = '#556677';
      setInterval(() => context.fillRect(0, 0, 320, 180), 100);
      const stream = canvas.captureStream(10);
      const track = stream.getVideoTracks()[0];
      const listeners: EventListener[] = [];
      w.__display.ended.push(listeners);
      const listen = track.addEventListener.bind(track) as (...args: unknown[]) => void;
      (track as unknown as { addEventListener: (...args: unknown[]) => void }).addEventListener = (type: unknown, listener: unknown, options?: unknown) => {
        if (type === 'ended') listeners.push(listener as EventListener);
        else listen(type, listener, options);
      };
      const stop = track.stop.bind(track);
      track.stop = () => {
        w.__display.stops += 1;
        stop();
      };
      return stream;
    };
  }, mode);
}

export const displayLog = (page: Page): Promise<DisplayLog> =>
  page.evaluate(() => {
    const d = (window as unknown as { __display: { requests: number; stops: number; ended: unknown[][] } }).__display;
    return { requests: d.requests, stops: d.stops, tracks: d.ended.length };
  });
/** How the next picker answers. */
export const displayMode = (page: Page, mode: DisplayMode): Promise<string> =>
  page.evaluate((value) => ((window as unknown as { __display: { mode: string } }).__display.mode = value), mode);
/** The browser's own "stop sharing" control: the newest screen track ends without the page's help. */
export const endDisplay = (page: Page): Promise<void> =>
  page.evaluate(() => {
    const d = (window as unknown as { __display: { ended: EventListener[][] } }).__display;
    for (const listener of d.ended[d.ended.length - 1] ?? []) listener(new Event('ended'));
  });
/** The picker that `held` keeps open answers now. */
export const releaseDisplay = (page: Page): Promise<void> =>
  page.evaluate(() => (window as unknown as { __display: { release: () => void } }).__display.release());

/**
 * The boxes of the call at scroll 0, rounded: the picture and its 8 rem minimum, its 16 by 9 cap (of the
 * media column's width), the room left free at the foot of that column (`mediaFree`: what the picture could
 * still grow into, below the last shown part with its margin), the captions, the bar, the tiles inside the stage and, on a booking with the chat,
 * the side bar and Send. An element the page does not show has a zero box.
 */
export async function layoutOf(page: Page) {
  await page.evaluate(() => window.scrollTo(0, 0));
  return page.evaluate(() => {
    const element = (selector: string) => document.querySelector(selector) as HTMLElement | null;
    const box = (selector: string) => element(selector)?.getBoundingClientRect() ?? new DOMRect();
    const rect = (r: DOMRect) => ({ x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) });
    const stage = box('[data-call-stage]');
    const captions = box('[data-call-captions]');
    const bar = box('[data-call-controls]');
    const chat = element('[data-call-chat]');
    const media = element('.call-media');
    const parts = media ? [...media.children].filter((c) => c.getClientRects().length > 0) : [];
    const lowest = Math.max(...parts.map((c) => c.getBoundingClientRect().bottom + Number.parseFloat(getComputedStyle(c).marginBottom)));
    const mediaInside = media ? media.getBoundingClientRect().bottom - Number.parseFloat(getComputedStyle(media).paddingBottom) : 0;
    return {
      scrollY: window.scrollY,
      stage: rect(stage),
      stageFoot: Math.round(stage.bottom),
      stageMinimum: Math.round(Number.parseFloat(getComputedStyle(element('[data-call-stage]') as HTMLElement).minHeight)),
      cap: Math.round((box('.call-media').width * 9) / 16),
      mediaFree: parts.length ? Math.round(mediaInside - lowest) : 0,
      captionsTop: Math.round(captions.top),
      captionsFoot: Math.round(captions.bottom),
      barTop: Math.round(bar.top),
      gap: Math.round(captions.top - stage.bottom),
      self: rect(box('.call-self')),
      remote: rect(box('[data-call-remote]')),
      share: rect(box('[data-call-share-view]')),
      chat: { ...rect(box('[data-call-chat]')), foot: Math.round(box('[data-call-chat]').bottom), scrolls: chat ? chat.scrollHeight > chat.clientHeight : false },
      sendFoot: Math.round(box('[data-call-chat-send]').bottom),
    };
  });
}
export type Layout = Awaited<ReturnType<typeof layoutOf>>;

/**
 * The width of the call room (ADR 0123 point 20) and whether header, call and footer are in line, in pixels:
 * the edges of the header's content (its padding centres it, site.css) and of `main` and the footer (each as
 * wide as the page width and centred).
 */
export async function roomOf(page: Page) {
  return page.evaluate(() => {
    const edges = (selector: string, inside: boolean) => {
      const element = document.querySelector(selector) as HTMLElement;
      const box = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      const [left, right] = inside ? [parseFloat(style.paddingLeft), parseFloat(style.paddingRight)] : [0, 0];
      return { left: Math.round(box.left + left), right: Math.round(box.right - right) };
    };
    return {
      window: document.documentElement.clientWidth,
      rem: parseFloat(getComputedStyle(document.documentElement).fontSize),
      // The organisation's page width as its theme sets it on the root, `60rem` or `1200px`.
      token: getComputedStyle(document.documentElement).getPropertyValue('--booking-max-width').trim(),
      main: Math.round((document.querySelector('main') as HTMLElement).getBoundingClientRect().width),
      spacing: Math.round(parseFloat(getComputedStyle(document.querySelector('main') as HTMLElement).paddingLeft)),
      header: edges('.site-header', true),
      call: edges('main', false),
      footer: edges('.site-footer', false),
    };
  });
}

/** The windows the call room is measured in: below 80 rem, at it, and two large screens. */
export const ROOM_SIZES = [
  { width: 1240, height: 800 },
  { width: 1280, height: 800 },
  { width: 1920, height: 1080 },
  { width: 2560, height: 1440 },
];

/**
 * The call room's width in the call (ADR 0123 point 20): below 80 rem the organisation's page width (its
 * `--booking-max-width`, 60 rem by default), from 80 rem the larger of that and 120 rem, never wider than the window; header, call and footer
 * in line. `before` is the room's width on the page before the call, which keeps the organisation's width.
 */
export async function expectTheCallRoom(page: Page, before: number): Promise<void> {
  const room = await roomOf(page);
  const said = JSON.stringify(room);
  const organisation = parseFloat(room.token) * (room.token.endsWith('rem') ? room.rem : 1);
  expect(before, `the page before the call is not the organisation's width: ${said}`).toBe(Math.min(organisation, room.window));
  const wide = room.window >= 80 * room.rem ? Math.max(organisation, 120 * room.rem) : organisation;
  expect(room.main, `the call room is not as wide as it should be: ${said}`).toBe(Math.min(wide, room.window));
  // The header's content starts where `main` does, or, where the room fills the window, where its content does
  // (both then keep the page's own spacing from the window's edge).
  const inLine = [room.call.left, room.call.left + room.spacing].includes(room.header.left);
  expect(inLine, `header and call not in line: ${said}`).toBe(true);
  expect(room.header.left - room.call.left, `header not centred over the call: ${said}`).toBe(room.call.right - room.header.right);
  expect(room.footer, `footer and call not in line: ${said}`).toEqual(room.call);
}
