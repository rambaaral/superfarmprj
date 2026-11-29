/* 이미지 전자서명(선택 사용, 결정 P018). 서명 그림은 이 브라우저 안에서만 다룬다 — 서버로 보내지 않는다.
   - 서명 파일 입력은 어떤 <form>에도 들어 있지 않고 name이 없다. 이 스크립트가 서버에 보내는 요청은 GET 둘뿐이다
     (서명 없는 PDF 받기, 서명 칸 위치 받기). 그림은 fetch의 본문에 넣지 않는다.
   - 그림(PNG·JPG, 2MB 이하)을 canvas에서 읽어 밝은 배경을 투명하게 만든 뒤(끌 수 있다) pdf-lib로 PDF의 「(날인)」 자리에 얹는다.
   - 서명 둘레의 여백은 잘라낸다(끌 수 있다) — 여백이 넓은 그림도 서명이 칸 크기에 맞게 들어간다.
   - 결과 PDF는 이 컴퓨터로 내려받는다. 서버에 저장되지 않으므로, 확인한 뒤 서명본 제출 칸에 직접 첨부해 제출한다.
   - 전자서명을 켜면 맨 위의 HWPX·HWP·PDF 내려받기 줄이 숨고, 출력은 서명 넣은 PDF만 된다(HWPX·HWP에는 서명이 들어가지 않는다). */
(() => {
  const box = document.querySelector('.hpc-esign');
  if (!box) return;
  const MAX_BYTES = 2 * 1024 * 1024, TYPES = ['image/png', 'image/jpeg'], NAME = /\.(png|jpe?g)$/i;
  const SIGN_HEIGHT = 34, SIGN_MAX_WIDTH = 96;   // PDF 포인트(1pt = 1/72인치). 높이 약 12mm
  const panel = box.querySelector('.hpc-esign-panel'), status = box.querySelector('.hpc-esign-status');
  const modes = box.querySelectorAll('input[data-esign-mode]'), clear = box.querySelector('[data-esign-clear]'), trim = box.querySelector('[data-esign-trim]');
  const actions = document.querySelector('.portal-service .hpc-doc-downloads');
  // 안내 문구는 전자서명 상자 밖(내려받기 줄 뒤)에 놓인다. 한 번만 만들어 두고 켤 때 넣고 끌 때 뺀다(고를 때마다 새로 만들지 않는다).
  const note = document.createElement('p');
  note.className = 'hpc-esign-pdf-only';
  note.textContent = '전자서명을 쓰는 동안에는 아래 「서명 넣은 PDF 내려받기」로 PDF만 받습니다. HWPX·HWP에는 서명이 들어가지 않습니다.';
  const slots = { applicant: { file: null, png: null, width: 0, height: 0 }, approver: { file: null, png: null, width: 0, height: 0 } };
  let lastUrl = '';
  const say = (text, bad) => { status.textContent = text; status.classList.toggle('error', !!bad); };

  function setMode(on) {
    panel.hidden = !on;
    box.dataset.mode = on ? 'on' : 'off';
    // 전자서명을 쓰면 맨 위의 HWPX·HWP·PDF 내려받기 줄을 숨긴다(서명 없는 문서를 받아 가지 않게). 끄면 다시 보인다.
    if (actions) {
      actions.hidden = on;
      if (on) actions.insertAdjacentElement('afterend', note); else note.remove();
    }
    say(on ? '서명 그림을 고르면 이 화면에서만 처리합니다. 서버로 보내지 않습니다.' : '');
  }
  // 두 선택 단추는 name이 없어(서버로 가지 않게) 브라우저가 한 묶음으로 다루지 않는다. 하나를 고르면 다른 하나를 여기서 끈다.
  modes.forEach((m) => m.addEventListener('change', () => { if (!m.checked) return; modes.forEach((o) => { if (o !== m) o.checked = false; }); setMode(m.value === 'on'); }));

  function load(file) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file), img = new Image();
      img.onload = () => { URL.revokeObjectURL(url); resolve(img); };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('그림 파일을 읽을 수 없습니다. PNG 또는 JPG 파일인지 확인해 주세요.')); };
      img.src = url;
    });
  }

  /* 밝은 배경을 투명하게: 이미 투명한 곳이 있는 PNG는 그대로 둔다. 흰색에 가까울수록 투명하게, 경계는 부드럽게. */
  function clearBackground(ctx, w, h) {
    const image = ctx.getImageData(0, 0, w, h), d = image.data;
    for (let i = 3; i < d.length; i += 4) if (d[i] < 250) return false;
    for (let i = 0; i < d.length; i += 4) {
      const light = Math.min(d[i], d[i + 1], d[i + 2]);
      if (light >= 235) d[i + 3] = 0; else if (light > 190) d[i + 3] = Math.round(255 * (235 - light) / 45);
    }
    ctx.putImageData(image, 0, 0);
    return true;
  }

  /* 서명이 있는 곳만 남기는 상자: 투명하지 않고(배경을 지우지 않은 그림이면 밝지도 않은) 점들을 감싼다. 둘레에 조금 여유를 둔다.
     서명을 찾지 못하면(빈 그림) null — 그림을 그대로 쓴다. */
  function inkBox(ctx, w, h) {
    const d = ctx.getImageData(0, 0, w, h).data;
    let left = w, top = h, right = -1, bottom = -1;
    for (let y = 0; y < h; y++) {
      for (let x = 0, i = y * w * 4; x < w; x++, i += 4) {
        if (d[i + 3] < 40 || Math.min(d[i], d[i + 1], d[i + 2]) >= 225) continue;
        if (x < left) left = x; if (x > right) right = x; if (y < top) top = y; if (y > bottom) bottom = y;
      }
    }
    if (right < left || bottom < top) return null;
    const pad = Math.max(2, Math.round(Math.max(right - left, bottom - top) * 0.04));
    left = Math.max(0, left - pad); top = Math.max(0, top - pad); right = Math.min(w - 1, right + pad); bottom = Math.min(h - 1, bottom + pad);
    return { x: left, y: top, w: right - left + 1, h: bottom - top + 1 };
  }

  async function prepare(key) {
    const slot = slots[key], canvas = box.querySelector(`canvas[data-esign-preview="${key}"]`);
    slot.png = null;
    if (!slot.file) { canvas.hidden = true; return; }
    const img = await load(slot.file);
    const scale = Math.min(1, 1200 / Math.max(img.naturalWidth, img.naturalHeight));
    let w = Math.max(1, Math.round(img.naturalWidth * scale)), h = Math.max(1, Math.round(img.naturalHeight * scale));
    let work = document.createElement('canvas'); work.width = w; work.height = h;
    const ctx = work.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(img, 0, 0, w, h);
    if (clear.checked) clearBackground(ctx, w, h);
    const cut = trim && trim.checked ? inkBox(ctx, w, h) : null;
    if (cut && (cut.w < w || cut.h < h)) {
      const cropped = document.createElement('canvas'); cropped.width = cut.w; cropped.height = cut.h;
      cropped.getContext('2d').drawImage(work, cut.x, cut.y, cut.w, cut.h, 0, 0, cut.w, cut.h);
      work = cropped; w = cut.w; h = cut.h;
    }
    const blob = await new Promise((resolve) => work.toBlob(resolve, 'image/png'));
    slot.png = new Uint8Array(await blob.arrayBuffer()); slot.width = w; slot.height = h;
    canvas.width = w; canvas.height = h; canvas.getContext('2d').drawImage(work, 0, 0); canvas.hidden = false;
  }

  async function pick(input) {
    const key = input.dataset.esignFile, file = input.files[0] || null;
    slots[key].file = null;
    try {
      if (file) {
        if (!TYPES.includes(file.type) || !NAME.test(file.name)) throw new Error('서명 그림은 PNG 또는 JPG 파일만 쓸 수 있습니다.');
        if (file.size > MAX_BYTES) throw new Error('서명 그림은 2MB 이하로 골라 주세요.');
        slots[key].file = file;
      }
      await prepare(key);
      say(file ? '서명 그림을 준비했습니다. 아래에서 미리 보거나 내려받으세요.' : '');
    } catch (error) { input.value = ''; slots[key].file = null; await prepare(key).catch(() => {}); say(error.message, true); }
  }
  box.querySelectorAll('input[data-esign-file]').forEach((input) => input.addEventListener('change', () => pick(input)));
  [clear, trim].forEach((option) => option && option.addEventListener('change', async () => { for (const key of Object.keys(slots)) await prepare(key).catch(() => {}); }));

  function library() {
    if (window.PDFLib) return Promise.resolve(window.PDFLib);
    return new Promise((resolve, reject) => {
      const s = document.createElement('script'); s.src = box.dataset.lib;
      s.onload = () => resolve(window.PDFLib); s.onerror = () => reject(new Error('PDF 처리 도구를 불러오지 못했습니다.'));
      document.head.append(s);
    });
  }

  async function compose() {
    const chosen = Object.keys(slots).filter((key) => slots[key].png);
    if (!chosen.length) throw new Error('서명 그림을 하나 이상 골라 주세요.');
    say('서명 없는 PDF를 받아 이 브라우저에서 서명을 얹는 중입니다…');
    const [PDFLib, pdfResponse, slotResponse] = await Promise.all([
      library(), fetch(box.dataset.pdf, { credentials: 'same-origin', cache: 'no-store' }), fetch(box.dataset.slots, { credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' } })]);
    if (!pdfResponse.ok) throw new Error('PDF를 받지 못했습니다. 잠시 뒤 다시 해 주세요.');
    if (!slotResponse.ok) throw new Error('서명 칸 위치를 받지 못했습니다.');
    const where = (await slotResponse.json()).slots || {};
    const pdf = await PDFLib.PDFDocument.load(await pdfResponse.arrayBuffer());
    const pages = pdf.getPages();
    for (const key of chosen) {
      const at = where[key];
      if (!at || !pages[at.page]) throw new Error('문서에서 서명 칸((날인))의 위치를 찾지 못했습니다. 전자서명 없이 출력해 날인해 주세요.');
      const image = await pdf.embedPng(slots[key].png);
      let height = SIGN_HEIGHT, width = height * slots[key].width / slots[key].height;
      if (width > SIGN_MAX_WIDTH) { width = SIGN_MAX_WIDTH; height = width * slots[key].height / slots[key].width; }
      pages[at.page].drawImage(image, { x: at.x - width / 2, y: at.y - height / 2, width, height });
    }
    return new Blob([await pdf.save()], { type: 'application/pdf' });
  }

  async function run(button) {
    if (box.dataset.busy) return;
    box.dataset.busy = '1';
    try {
      const blob = await compose();
      if (lastUrl) URL.revokeObjectURL(lastUrl);
      lastUrl = URL.createObjectURL(blob);
      box.dataset.signedBytes = String(blob.size);
      if (button.dataset.esignRun === 'preview') { window.open(lastUrl, '_blank', 'noopener'); say('새 탭에 서명을 넣은 PDF를 열었습니다. 위치를 확인한 뒤 내려받으세요.'); }
      else {
        const a = document.createElement('a'); a.href = lastUrl; a.download = box.dataset.name; document.body.append(a); a.click(); a.remove();
        say('서명을 넣은 PDF를 내려받았습니다. 이 파일은 서버에 저장되지 않았습니다. 확인한 뒤 서명본 제출 칸에 직접 첨부해 제출해 주세요.');
      }
    } catch (error) { say(error.message || '전자서명을 넣지 못했습니다.', true); }
    finally { delete box.dataset.busy; }
  }
  box.querySelectorAll('button[data-esign-run]').forEach((button) => button.addEventListener('click', () => run(button)));
  window.addEventListener('pagehide', () => { if (lastUrl) URL.revokeObjectURL(lastUrl); });
})();
