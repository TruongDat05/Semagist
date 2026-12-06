import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

test('Deep Research removes Show full affordance while preserving progressive reveal', () => {
  const readerSrc = read('../src/Reader.tsx');
  const i18nExtSrc = read('../src/i18n-extended.ts');
  assert.equal(readerSrc.includes('pl-deep-reveal-skip'), false);
  assert.equal(readerSrc.includes('reader.deepShowFull'), false);
  assert.equal(readerSrc.includes('skipToEnd'), false);
  assert.equal(i18nExtSrc.includes('reader.deepShowFull'), false);
  assert.equal(readerSrc.includes('useProgressiveDeepReveal'), true);
  assert.equal(readerSrc.includes('pl-deep-reveal-status'), true);
});

test('Reader left sidebar keeps AccountMenu pinned outside scrollable navigation and bounded on mobile', () => {
  const readerSrc = read('../src/Reader.tsx');
  const readerCss = read('../src/reader.css');
  const accountCss = read('../src/components/AccountMenu.css');

  const scrollStart = readerSrc.indexOf('<div className="pl-toc-scroll">');
  const accountStart = readerSrc.indexOf('<AccountMenu', scrollStart);
  assert.ok(scrollStart > 0 && accountStart > scrollStart);
  const between = readerSrc.slice(scrollStart, accountStart);
  assert.equal(between.includes('pl-reader-nav-links'), true);
  assert.equal(between.includes('<nav>'), true);
  assert.equal(between.includes('pl-reader-history'), true);

  assert.equal(readerCss.includes('grid-template-rows: minmax(0, 1fr);'), true);
  assert.equal(readerCss.includes('.pl-toc-scroll'), true);
  assert.equal(readerCss.includes('.pl-toc-scroll > nav'), true);
  assert.equal(/\.pl-acct-menu--sidebar\s*\{[^}]*flex-shrink:\s*0;/.test(accountCss), true);
});

test('Web HistoryView provides accessible delete confirmation, pending state, 409 handling, and all-locale keys', () => {
  const historySrc = read('../src/components/HistoryView.tsx');
  const appSrc = read('../src/App.tsx');
  const readerSrc = read('../src/Reader.tsx');
  const stylesCss = read('../src/styles.css');
  const i18nExtSrc = read('../src/i18n-extended.ts');

  assert.equal(stylesCss.includes('.sr-only {'), true);

  assert.equal(historySrc.includes('deleteConversation'), true);
  assert.equal(historySrc.includes('clearCachedConversationState'), true);
  assert.equal(historySrc.includes('role="group"'), true);
  assert.equal(historySrc.includes("event.key === 'Escape'"), true);
  assert.equal(historySrc.includes('aria-busy='), true);
  assert.equal(historySrc.includes('status === 409'), true);
  assert.equal(appSrc.includes('onConversationDeleted='), true);
  assert.equal(readerSrc.includes("'semagist-chat-deleted'"), true);

  for (const key of [
    'history.deleteAria',
    'history.confirmDeleteAria',
    'history.confirmDeleteLabel',
    'history.confirmDeleteBtn',
    'history.deleting',
    'history.deleteError',
    'history.activeChatDeleteError',
    'history.deletedNotice',
  ]) {
    const count = i18nExtSrc.split(`'${key}':`).length - 1;
    assert.equal(count, 6, `Expected 6 translations for ${key}, got ${count}`);
  }
});

test('Registration requires matching confirm password and provides all-locale keys', () => {
  const authSrc = read('../src/AuthDialogs.tsx');
  const i18nExtSrc = read('../src/i18n-extended.ts');

  assert.equal(authSrc.includes("'confirm_password'"), true);
  assert.equal(authSrc.includes('confirmPassword !== password'), true);
  assert.equal(authSrc.includes('auth.confirmPasswordLabel'), true);
  assert.equal(authSrc.includes('auth.passwordMismatch'), true);

  for (const key of [
    'auth.confirmPasswordLabel',
    'auth.confirmPasswordPlaceholder',
    'auth.confirmPasswordRequired',
    'auth.passwordMismatch',
    'auth.passwordMatch',
  ]) {
    const count = i18nExtSrc.split(`'${key}':`).length - 1;
    assert.equal(count, 6, `Expected 6 translations for ${key}, got ${count}`);
  }
});

test('PaperSource and Reader support figure add-note mode, empty-space dismiss, and math range expansion', () => {
  const annSrc = read('../src/annotations.ts');
  const paperSourceSrc = read('../src/components/PaperSource.tsx');
  const readerSrc = read('../src/Reader.tsx');

  assert.equal(annSrc.includes('closestMath(range.commonAncestorContainer)'), true);
  assert.equal(paperSourceSrc.includes('onFigureSelect'), true);
  assert.equal(paperSourceSrc.includes('onPaperBackgroundClick'), true);
  assert.equal(paperSourceSrc.includes('data-pl-figure-selected'), true);
  assert.equal(readerSrc.includes('pl-figure-note-toolbar'), true);
  assert.equal(readerSrc.includes('dismissFloatingNoteControls'), true);
});

test('Reader removes Semagist home button from top bar, supports figure drag-and-drop into Notes, and localizes drag hints', () => {
  const readerSrc = read('../src/Reader.tsx');
  const readerCss = read('../src/reader.css');
  const paperSourceSrc = read('../src/components/PaperSource.tsx');
  const notesPanelSrc = read('../src/components/NotesPanel.tsx');
  const i18nExtSrc = read('../src/i18n-extended.ts');

  assert.equal(readerSrc.includes('pl-reader-brand'), false);
  assert.equal(readerSrc.includes('Semagist homepage'), false);
  assert.equal(readerSrc.includes('pl-reader-back'), true);
  assert.equal(readerSrc.includes("t('reader.discover')"), true);
  assert.equal(readerCss.includes('.pl-reader-brand'), false);
  assert.equal(readerCss.includes('.pl-original { display: none; }'), true);

  assert.equal(paperSourceSrc.includes('onFigureDragStart'), true);
  assert.equal(paperSourceSrc.includes('data-pl-figure-dragging'), true);
  assert.equal(paperSourceSrc.includes('onFigureSelect'), true);
  assert.equal(readerSrc.includes('pl-figure-note-toolbar'), true);
  assert.equal(readerSrc.includes('pl-figure-drag-ghost'), true);
  assert.equal(readerSrc.includes('pl-note-drop-line'), true);
  assert.equal(readerSrc.includes('pl-figure-edge-dock'), true);
  assert.equal(readerSrc.includes('pl-chat-drop-banner'), true);
  assert.equal(readerSrc.includes('prepareFigureForChat'), true);
  assert.equal(readerSrc.includes('attachPaperFigure'), true);
  assert.equal(readerSrc.includes('handleFigureAskAgent'), true);
  assert.equal(readerSrc.includes('overChatPanel'), true);
  assert.equal(readerSrc.includes('pl_cors'), true);
  assert.equal(notesPanelSrc.includes('insertTarget'), true);
  assert.equal(notesPanelSrc.includes('pl-notes-drop-banner'), true);

  for (const key of [
    'ann.dragFigureHint',
    'ann.dropFigureHere',
    'ann.dropFigureEdge',
    'ann.dropFigureChat',
    'ann.dropFigureChatEdge',
  ]) {
    const count = i18nExtSrc.split(`'${key}':`).length - 1;
    assert.equal(count, 6, `Expected 6 translations for ${key}, got ${count}`);
  }
});

test('Landing aligns rotating hero phrases to top and uses inline span SplitText tags', () => {
  const landingCss = read('../src/landing.css');
  const motionSrc = read('../src/components/PremiumMotion.tsx');

  assert.equal(/\.pm-rotating-wrap\s*\{[^}]*align-items:\s*start;/.test(landingCss), true);
  assert.equal(/\.pm-rotating-phrase\s*\{[^}]*text-wrap:\s*normal;/.test(landingCss), true);
  assert.equal(motionSrc.includes("tag: Tag === 'span' ? 'span' : 'div'"), true);
  assert.equal(motionSrc.includes("tag: 'span'"), true);
});

test('iPad and Safari touch annotation handling supports Safari 17 composed ranges, touch selection toolbar, and accessible toggle', () => {
  const annSrc = read('../src/annotations.ts');
  const paperSourceSrc = read('../src/components/PaperSource.tsx');
  const toolbarSrc = read('../src/components/SelectionToolbar.tsx');
  const notesCss = read('../src/components/notes.css');
  const readerSrc = read('../src/Reader.tsx');
  const readerCss = read('../src/reader.css');

  assert.equal(annSrc.includes("inputMode?: 'mouse' | 'pen' | 'touch'"), true);
  assert.equal(annSrc.includes('variadic.call(docSel, shadowRoot)'), true);

  assert.equal(paperSourceSrc.includes('-webkit-touch-callout: none'), true);
  assert.equal(paperSourceSrc.includes("window.addEventListener('pointercancel', onPointerUp)"), true);
  assert.equal(paperSourceSrc.includes("window.addEventListener('touchend', onTouchEnd)"), true);
  assert.equal(paperSourceSrc.includes("window.addEventListener('touchcancel', onTouchEnd)"), true);
  assert.equal(paperSourceSrc.includes('toolbarGuardUntilRef'), true);

  assert.equal(toolbarSrc.includes("draft.inputMode === 'touch'"), true);
  assert.equal(toolbarSrc.includes("document.addEventListener('pointerdown', onPointerDown)"), true);
  assert.equal(notesCss.includes('@media (pointer: coarse)'), true);

  assert.equal(readerSrc.includes("draft.inputMode !== 'touch'"), true);
  assert.equal(readerSrc.includes('pl-ann-bar-toggle'), true);
  assert.equal(readerCss.includes('.pl-ann-bar-toggle'), true);
});

test('Landing does not link to an unverified extension listing', () => {
  const landingSrc = read('../src/Landing.tsx');
  const i18nSrc = read('../src/i18n.tsx');
  assert.equal(landingSrc.includes('chromewebstore.google.com/detail/'), false);
  assert.equal(landingSrc.includes('CHROME_EXTENSION_STORE_URL'), false);
  assert.equal(landingSrc.includes("t('landing.extStoreNote')"), true);

  for (const key of ['landing.extInstallBtn', 'landing.extStoreNote']) {
    const count = i18nSrc.split(`'${key}':`).length - 1;
    assert.equal(count, 6, `Expected 6 translations for ${key}, got ${count}`);
  }
});
