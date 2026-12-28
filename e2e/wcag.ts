/**
 * The WCAG 2.2 AA checks that axe-core does not make, one home for every page (ADR 0161): a walk
 * with the Tab key (2.1.1 Keyboard, 2.1.2 No keyboard trap, 2.4.3 Focus order, 2.4.7 Focus visible,
 * 2.4.11 Focus not obscured, and 1.4.3 Contrast of a control while it has focus), reflow (1.4.10)
 * and larger text spacing (1.4.12). They know no page and no component: a fault that a person or an
 * auditor finds becomes a check here, so that it is looked for everywhere, and never a test of the
 * one page it was found on. Each returns its problems as sentences that name the element, and never
 * a value a person typed. tests/wcag-checks.spec.ts proves that each finds its fault.
 *
 * docs/accessibility/criteria.toml names these checks as the evidence of their criteria.
 */
import type { Page } from '@playwright/test';

/** What a press of Tab reached: the number the page gave the control, and what is wrong with it. */
interface Stop {
  id: number;
  indicator: boolean;
  covered: boolean;
  /** The contrast of its text while it has focus, when that is too low; else null. */
  faint: string | null;
}

/**
 * Number every control a keyboard user must reach, in document order, and remember how it looks
 * without focus. Shadow roots are included (the widget). A group of radio buttons is one stop, and
 * a control that is hidden, disabled, inert or `tabindex="-1"` (roving tabindex) is none. `ordered`
 * are the controls with a positive tabindex, which take an order of their own.
 */
async function numberControls(page: Page): Promise<{ names: string[]; ordered: string[] }> {
  return page.evaluate(() => {
    const names: string[] = [];
    const ordered: string[] = [];
    const radios = new Set<string>();
    const w = window as unknown as { __stops: WeakMap<Element, number>; __look: Map<number, string> };
    w.__stops = new WeakMap();
    w.__look = new Map();
    // The next Tab starts at the top, also after an earlier walk: focus on the body, then none.
    document.body.tabIndex = -1;
    document.body.focus({ preventScroll: true });
    document.body.blur();
    document.body.removeAttribute('tabindex');
    const visit = (root: Document | ShadowRoot): void => {
      for (const el of root.querySelectorAll<HTMLElement>('*')) {
        if (el.shadowRoot) visit(el.shadowRoot);
        const control = el.matches(
          'a[href], button, input:not([type="hidden"]), select, textarea, summary, [tabindex], audio[controls], video[controls]',
        );
        if (!control || el.tabIndex < 0 || el.matches(':disabled') || el.closest('[inert]')) continue;
        if (el.matches('summary') && el.parentElement?.querySelector('summary') !== el) continue;
        if (!el.checkVisibility({ visibilityProperty: true })) continue;
        if (el instanceof HTMLInputElement && el.type === 'radio') {
          const group = `${el.form?.action ?? ''}|${el.form?.id ?? ''}|${el.name}`;
          const members = [...root.querySelectorAll<HTMLInputElement>('input[type="radio"]')].filter(
            (r) => r.name === el.name && r.form === el.form,
          );
          const checked = members.find((r) => r.checked);
          if (checked ? checked !== el : radios.has(group)) continue;
          radios.add(group);
        }
        const s = getComputedStyle(el);
        w.__stops.set(el, names.length);
        w.__look.set(names.length, `${s.outline}|${s.boxShadow}|${s.border}|${s.backgroundColor}|${s.textDecoration}`);
        const label = el.id ? `#${el.id}` : (el.getAttribute('href') ?? el.getAttribute('name') ?? el.className);
        names.push(`${el.tagName.toLowerCase()} ${String(label).split('?')[0]}`);
        if (el.tabIndex > 0) ordered.push(names.at(-1)!);
      }
    };
    visit(document);
    return { names, ordered };
  });
}

/**
 * Return the components whose script did not load and that are empty for it: every other check would
 * pass on the empty place. A component with content of its own only adds to it.
 */
export async function missingComponents(page: Page): Promise<string[]> {
  return page.evaluate(() => [...document.querySelectorAll(':not(:defined):empty')].map((el) => `${el.localName} did not load`));
}

/** Read the focused element: which control it is, whether its focus shows and is not covered. */
async function readStop(page: Page): Promise<Stop | null> {
  return page.evaluate(() => {
    let el = document.activeElement as HTMLElement | null;
    while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement as HTMLElement;
    if (!el || el === document.body || el === document.documentElement) return null;
    const w = window as unknown as { __stops: WeakMap<Element, number>; __look: Map<number, string> };
    const id = w.__stops.get(el) ?? -1;
    const look = (e: Element): string => {
      const s = getComputedStyle(e);
      return `${s.outline}|${s.boxShadow}|${s.border}|${s.backgroundColor}|${s.textDecoration}`;
    };
    const ring = (e: Element): boolean => {
      const s = getComputedStyle(e);
      return s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 1;
    };
    // The ring may be on the control, on its label (a hidden checkbox) or on the box around it.
    const near = [el, el.parentElement, el.nextElementSibling, ...((el as HTMLInputElement).labels ?? [])];
    const indicator = ring(el) || look(el) !== w.__look.get(id) || near.some((e) => e !== null && ring(e));
    // 2.4.11 fails only when nothing of the control can be seen: try points across every line of it.
    const root = el.getRootNode() as Document | ShadowRoot;
    const boxes = [el, ...((el as HTMLInputElement).labels ?? [])].flatMap((e) => [...e.getClientRects()]);
    const seen = boxes.some((r) =>
      [0.1, 0.5, 0.9].some((fx) =>
        [0.1, 0.5, 0.9].some((fy) => {
          // Of a control larger than the window (a scrolling table) only the part inside counts.
          const [left, right] = [Math.max(r.left, 0), Math.min(r.right, window.innerWidth)];
          const [top, bottom] = [Math.max(r.top, 0), Math.min(r.bottom, window.innerHeight)];
          if (right <= left || bottom <= top) return false;
          const hit = root.elementFromPoint(left + (right - left) * fx, top + (bottom - top) * fy);
          return hit !== null && (el!.contains(hit) || hit.contains(el) || [...((el as HTMLInputElement).labels ?? [])].some((l) => l.contains(hit)));
        }),
      ),
    );
    // 1.4.3 while focused: axe sees a page at rest, and a focus style may change one colour of two.
    const canvas = new OffscreenCanvas(1, 1).getContext('2d', { willReadFrequently: true })!;
    const rgba = (colour: string): number[] => {
      canvas.clearRect(0, 0, 1, 1);
      canvas.fillStyle = colour;
      canvas.fillRect(0, 0, 1, 1);
      return [...canvas.getImageData(0, 0, 1, 1).data];
    };
    const luminance = (c: number[]): number => {
      const [r, g, b] = c.slice(0, 3).map((v) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
    };
    const texts = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let written: Element | null = null;
    while (written === null && texts.nextNode()) {
      const parent = texts.currentNode.parentElement!;
      const box = parent.getBoundingClientRect();
      if (texts.currentNode.textContent?.trim() && box.width > 1 && box.height > 1) written = parent;
    }
    let faint: string | null = null;
    if (written !== null) {
      let ground: number[] | null = null;
      for (let e: Element | null = written; e !== null && ground === null; e = e.parentElement ?? ((e.getRootNode() as ShadowRoot).host || null)) {
        const s = getComputedStyle(e);
        if (s.backgroundImage !== 'none') break; // A picture or gradient: a person judges it.
        const c = rgba(s.backgroundColor);
        if (c[3] === 255) ground = c;
        else if (c[3]! > 0) break;
      }
      const s = getComputedStyle(written);
      const ink = rgba(s.color);
      const size = parseFloat(s.fontSize);
      const least = size >= 24 || (size >= 18.66 && Number(s.fontWeight) >= 700) ? 3 : 4.5;
      if (ground !== null && ink[3] === 255) {
        const [high, low] = [luminance(ink), luminance(ground)].sort((a, b) => b - a) as [number, number];
        const ratio = (high + 0.05) / (low + 0.05);
        if (ratio < least) faint = `${ratio.toFixed(1)}:1`;
      }
    }
    return { id, indicator, covered: !seen, faint };
  });
}

/**
 * Walk the page with Tab from its top and return what a keyboard user would run into: a control
 * that is never reached, that is reached out of the document's order, whose focus does not show,
 * or that is unreadable or lies wholly under something else while it has focus.
 */
export async function keyboardProblems(page: Page): Promise<string[]> {
  const { names, ordered } = await numberControls(page);
  const problems = ordered.map((name) => `2.4.3 ${name} has a positive tabindex`);
  const reached: number[] = [];
  let repeated = 0;
  for (let press = 0; press < names.length + 25; press += 1) {
    await page.keyboard.press('Tab');
    const stop = await readStop(page);
    // Nothing has focus: it is with the browser between the last control and the first, or a
    // control let go of it. Going on tells the two apart: the first ends the walk below.
    if (stop === null) continue;
    if (stop.id < 0) continue; // A part of a control (the fields of a date input), or a scroller.
    if (stop.id === reached[0] && reached.length > 1) break;
    if (reached.includes(stop.id)) {
      repeated += 1;
      // A date field or a video player has several stops of its own; a trap never moves on.
      if (repeated > 20) {
        problems.push(`2.1.2 the focus does not leave ${names[stop.id]}`);
        break;
      }
      continue;
    }
    repeated = 0;
    const last = reached.at(-1);
    if (last !== undefined && stop.id < last) problems.push(`2.4.3 ${names[stop.id]} comes after ${names[last]}`);
    reached.push(stop.id);
    if (!stop.indicator) problems.push(`2.4.7 the focus does not show on ${names[stop.id]}`);
    if (stop.faint) problems.push(`1.4.3 ${names[stop.id]} has contrast ${stop.faint} while it has focus`);
    if (stop.covered) problems.push(`2.4.11 ${names[stop.id]} is covered while it has focus`);
  }
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur?.());
  names.forEach((name, id) => {
    if (!reached.includes(id)) problems.push(`2.1.1 Tab does not reach ${name}`);
  });
  return problems;
}

/**
 * Give every text the spacing of WCAG 1.4.12 and return the texts that are cut off by it and were
 * not before. The style is set through the CSSOM, which a content security policy leaves alone.
 */
export async function textSpacingProblems(page: Page): Promise<string[]> {
  return page.evaluate(async () => {
    const roots: (Document | ShadowRoot)[] = [document];
    for (const root of roots) {
      for (const el of root.querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
    }
    const cut = (): Map<Element, string> => {
      const found = new Map<Element, string>();
      for (const root of roots) {
        for (const el of root.querySelectorAll<HTMLElement>('body *, :host *')) {
          const s = getComputedStyle(el);
          const hides = (v: string): boolean => v === 'hidden' || v === 'clip';
          if (el.clientWidth <= 1 || el.clientHeight <= 1 || !el.innerText?.trim()) continue; // For screen readers only.
          const wide = hides(s.overflowX) && el.scrollWidth > el.clientWidth + 1;
          const tall = hides(s.overflowY) && el.scrollHeight > el.clientHeight + 1;
          if (wide || tall) found.set(el, `1.4.12 text is cut off in ${el.tagName.toLowerCase()}.${el.className}`);
        }
      }
      return found;
    };
    const before = cut();
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(
      '* { line-height: 1.5 !important; letter-spacing: 0.12em !important; word-spacing: 0.16em !important; } p { margin-block-end: 2em !important; }',
    );
    for (const root of roots) root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet];
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const problems = [...cut()].filter(([el]) => !before.has(el)).map(([, text]) => text);
    for (const root of roots) root.adoptedStyleSheets = root.adoptedStyleSheets.filter((s) => s !== sheet);
    return problems;
  });
}

/**
 * Return whether the page scrolls sideways at 320 px, which is also 400 % zoom on 1280 px (WCAG
 * 1.4.10), or which controls stick out of their box there. Leaves the window at that width.
 */
export async function reflowProblems(page: Page): Promise<string[]> {
  await page.setViewportSize({ width: 320, height: 800 });
  return page.evaluate(() => {
    const over = document.documentElement.scrollWidth - window.innerWidth;
    if (over <= 0) {
      // The page holds, but a control may still run through the padding or the edge of its box.
      const roots: (Document | ShadowRoot)[] = [document];
      for (const root of roots) for (const el of root.querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
      const controls = roots.flatMap((root) => [...root.querySelectorAll<HTMLElement>('input, select, textarea, button, .button')]);
      const out = controls.filter((el) => {
        if (el.clientWidth <= 1 || !el.checkVisibility({ visibilityProperty: true, opacityProperty: true })) return false;
        const right = el.getBoundingClientRect().right;
        for (let box = el.parentElement; box && box !== document.body; box = box.parentElement) {
          const s = getComputedStyle(box);
          if (s.overflowX !== 'visible' || ['absolute', 'fixed'].includes(s.position)) return false;
          if (s.display === 'inline' || s.display === 'contents') continue;
          if (right > box.getBoundingClientRect().right - parseFloat(s.borderRightWidth) - parseFloat(s.paddingRight) + 1) return true;
        }
        return false;
      });
      return out.map((el) => `1.4.10 a control sticks out of its box: ${el.tagName.toLowerCase()} ${el.id ? `#${el.id}` : `.${el.className}`}`);
    }
    // The innermost elements past the edge that no scroller of their own holds: they are the cause.
    const past = [...document.querySelectorAll<HTMLElement>('body *')].filter((el) => {
      if (el.getBoundingClientRect().right <= window.innerWidth + 1) return false;
      for (let p = el.parentElement; p; p = p.parentElement) if (getComputedStyle(p).overflowX !== 'visible') return false;
      return true;
    });
    const causes = past.filter((el) => !past.some((other) => other !== el && el.contains(other)));
    const names = [...new Set(causes.map((el) => `${el.tagName.toLowerCase()} ${el.id ? `#${el.id}` : `${el.parentElement?.className} > ${el.className}`}`))];
    return [`1.4.10 the page is ${over} px wider than a window of 320 px: ${names.slice(0, 5).join(', ')}`];
  });
}

/**
 * Return the ordinary words that the width now set breaks in the middle: the reader sees "decem" and
 * "ber" because a column was left too narrow. Text that has no place to break (an address, a code)
 * may break anywhere, and so may a word that the browser hyphenates.
 */
export async function brokenWords(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const longest = 20; // Letters; at the body size this fits well within a window of 320 px.
    const roots: (Document | ShadowRoot)[] = [document];
    for (const root of roots) for (const el of root.querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
    const problems = new Set<string>();
    for (const root of roots) {
      const walker = document.createTreeWalker(root instanceof Document ? root.body : root, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const parent = node.parentElement;
        if (!parent || parent.closest('pre, script, style')) continue;
        // Not shown (a closed menu), for screen readers only, or hyphenated.
        const seen = parent.checkVisibility({ visibilityProperty: true, opacityProperty: true });
        if (!seen || parent.clientWidth === 1 || getComputedStyle(parent).hyphens === 'auto') continue;
        for (const word of (node.textContent ?? '').matchAll(/(?<![^\s(])\p{L}{2,}[.,:;!?)]*(?=\s|$)/gu)) {
          if (word[0].length > longest) continue;
          const range = document.createRange();
          range.setStart(node, word.index);
          range.setEnd(node, word.index + word[0].length);
          const lines = new Set([...range.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top)));
          if (lines.size > 1) problems.add(`a word is broken in ${parent.tagName.toLowerCase()}.${parent.className}: ${word[0]}`);
        }
      }
    }
    return [...problems];
  });
}
