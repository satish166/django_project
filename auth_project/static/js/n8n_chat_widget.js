(() => {
  const root = document.getElementById('vv-chat-root');
  if (!root) return;

  const WEBHOOK = root.dataset.webhookUrl || '';
  const HISTORY_URL = root.dataset.historyUrl || '/api/agent/history/';
  const PRODUCTS_URL = root.dataset.productsUrl || '/api/products/';
  const TOKEN_URL = root.dataset.tokenUrl || '/api/agent/token/';
  const IS_AUTH = root.dataset.auth === '1';
  const LOGIN_URL = root.dataset.loginUrl || '/auth/login/';
  const USER_ID = root.dataset.userId || 'guest';
  const GUEST_HIST_KEY = 'vv_guest_hist_v1';
  const SESS_KEY = `vv_chat_sid_${USER_ID}`;
  const OPEN_KEY = `vv_chat_open_${USER_ID}`;
  const TOKEN_KEY = `vv_chat_tok_${USER_ID}`;
  const LANG_KEY = 'vv_voice_lang';
  const SPEAK_KEY = 'vv_voice_speak';
  const NAV_TAG_RE = /\[\[NAV:([^\]]+)\]\]/gi;
  const PROD_TAG_RE = /\[\[PRODUCT:(\d+)\]\]/gi;
  const SAFE_NAV_RE = /^\/(?:$|shop\/?(?:\?[^\s<>"']*)?$|products\/(?:\d+\/)?$|cart\/?$|checkout\/?$|orders\/(?:\d+\/)?(?:\?status=[a-z]+)?$|wishlist\/?$|auth\/(?:profile|dashboard)\/?$|admin\/?(?:[a-z0-9_/-]*)?$)/i;

  const fab = document.getElementById('vv-fab');
  const panel = document.getElementById('vv-panel');
  const body = document.getElementById('vv-body');
  const welcome = document.getElementById('vv-welcome');
  const form = document.getElementById('vv-form');
  const input = document.getElementById('vv-input');
  const sendBtn = document.getElementById('vv-send');
  const closeBtn = document.getElementById('vv-close');
  const clearBtn = document.getElementById('vv-clear');
  const langBtn = document.getElementById('vv-lang');
  const liveBtn = document.getElementById('vv-live');
  const speakBtn = document.getElementById('vv-speak');
  const micBtn = document.getElementById('vv-mic');
  const voiceBar = document.getElementById('vv-voice-bar');
  const voiceLabel = document.getElementById('vv-voice-label');
  const voiceStopBtn = document.getElementById('vv-voice-stop');

  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  const hasTTS = typeof window.speechSynthesis !== 'undefined' && typeof window.SpeechSynthesisUtterance !== 'undefined';

  let isBusy = false;
  let historyLoaded = false;
  let catalogCache = null;
  let activeSessionId = sessionStorage.getItem(SESS_KEY) || '';
  let voiceLang = localStorage.getItem(LANG_KEY) === 'hi-IN' ? 'hi-IN' : 'en-IN';
  let speakEnabled = localStorage.getItem(SPEAK_KEY) !== '0';
  let isLiveMode = false;
  let isListening = false;
  let recognition = null;
  let finalTranscript = '';
  let resumeTimer = null;

  const syncVoiceUI = () => {
    const langText = langBtn.querySelector('span');
    if (langText) langText.textContent = voiceLang === 'hi-IN' ? 'Hindi' : 'English';
    speakBtn.classList.toggle('is-active', speakEnabled);
    speakBtn.setAttribute('aria-pressed', speakEnabled ? 'true' : 'false');
    const spIcon = speakBtn.querySelector('i');
    if (spIcon) spIcon.className = speakEnabled ? 'bi bi-volume-up' : 'bi bi-volume-mute';
    const spText = speakBtn.querySelector('span');
    if (spText) spText.textContent = speakEnabled ? 'Voice On' : 'Muted';
    liveBtn.classList.toggle('is-live', isLiveMode);
    liveBtn.setAttribute('aria-pressed', isLiveMode ? 'true' : 'false');
    const liveText = liveBtn.querySelector('span');
    if (liveText) liveText.textContent = isLiveMode ? 'Live On' : 'Live Voice';
    micBtn.classList.toggle('is-listening', isListening);
  };

  const showVoiceBar = (text, listening = false, warning = false) => {
    voiceLabel.textContent = text;
    voiceBar.classList.toggle('is-listening', listening);
    voiceBar.classList.toggle('is-warning', warning);
    voiceStopBtn.textContent = warning ? 'OK' : 'Stop';
    voiceBar.hidden = false;
  };

  const hideVoiceBar = () => {
    voiceBar.hidden = true;
    voiceBar.classList.remove('is-listening', 'is-warning');
    voiceStopBtn.textContent = 'Stop';
  };

  const toSpeakableText = (raw) => {
    let t = String(raw || '')
      .replace(NAV_TAG_RE, '')
      .replace(PROD_TAG_RE, '')
      .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
      .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
      .replace(/https?:\/\/\S+/g, '')
      .replace(/[`*_#>]+/g, ' ')
      .replace(/₹\s*/g, 'rupees ')
      .replace(/\s+/g, ' ')
      .trim();
    if (t.length > 420) {
      t = `${t.slice(0, 420).replace(/\s+\S*$/, '')}. Check the chat for full details.`;
    }
    return t;
  };

  const stopSpeaking = () => {
    if (hasTTS) {
      try { window.speechSynthesis.cancel(); } catch {}
    }
  };

  const stopListening = () => {
    if (resumeTimer) {
      clearTimeout(resumeTimer);
      resumeTimer = null;
    }
    isListening = false;
    if (recognition) {
      try { recognition.onresult = null; recognition.onend = null; recognition.onerror = null; recognition.stop(); } catch {}
      recognition = null;
    }
    syncVoiceUI();
  };

  const stopAllVoice = ({ exitLive = false } = {}) => {
    if (exitLive) isLiveMode = false;
    stopListening();
    stopSpeaking();
    hideVoiceBar();
    syncVoiceUI();
  };

  const pickVoice = () => {
    if (!hasTTS) return null;
    const voices = window.speechSynthesis.getVoices() || [];
    const target = voiceLang.toLowerCase();
    const shortLang = target.split('-')[0];
    return (
      voices.find((v) => v.lang && v.lang.toLowerCase() === target) ||
      voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(shortLang)) ||
      null
    );
  };

  const speakText = (text, onDone) => {
    const clean = toSpeakableText(text);
    if (!hasTTS || !speakEnabled || !clean) {
      if (onDone) onDone();
      return;
    }
    stopSpeaking();
    showVoiceBar(isLiveMode ? 'Speaking (Live mode)...' : 'Speaking reply...', false);
    const utter = new SpeechSynthesisUtterance(clean);
    utter.lang = voiceLang;
    utter.rate = 1.03;
    const chosen = pickVoice();
    if (chosen) utter.voice = chosen;

    let finished = false;
    const done = () => {
      if (finished) return;
      finished = true;
      clearTimeout(guard);
      if (!isListening && !isBusy) {
        if (!isLiveMode) hideVoiceBar();
      }
      if (onDone) onDone();
    };
    utter.onend = done;
    utter.onerror = done;
    // Safety fallback in case a browser never fires onend
    const guard = setTimeout(done, Math.min(20000, Math.max(4000, clean.length * 95)));
    try {
      window.speechSynthesis.speak(utter);
    } catch {
      done();
    }
  };

  const startListening = () => {
    if (!SpeechRec) {
      isLiveMode = false;
      syncVoiceUI();
      showVoiceBar('Voice input works in Chrome / Edge.', false, true);
      return;
    }
    if (isBusy || panel.hidden) return;
    stopSpeaking();
    stopListening();

    finalTranscript = '';
    const rec = new SpeechRec();
    recognition = rec;
    rec.lang = voiceLang;
    rec.interimResults = true;
    rec.continuous = false;
    rec.maxAlternatives = 1;

    isListening = true;
    showVoiceBar(
      voiceLang === 'hi-IN'
        ? (isLiveMode ? 'Sun raha hoon (Live)... boliye' : 'Sun raha hoon... boliye')
        : (isLiveMode ? 'Listening (Live)... speak now' : 'Listening... speak now'),
      true
    );
    syncVoiceUI();

    rec.onresult = (event) => {
      let interim = '';
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const chunk = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalTranscript += `${chunk} `;
        } else {
          interim += chunk;
        }
      }
      input.value = `${finalTranscript}${interim}`.trim();
    };

    rec.onerror = (event) => {
      const err = event && event.error;
      isListening = false;
      recognition = null;
      syncVoiceUI();
      if (err === 'not-allowed' || err === 'service-not-allowed') {
        isLiveMode = false;
        syncVoiceUI();
        showVoiceBar('Allow Microphone in browser site settings (icon left of URL), then reload.', false, true);
      } else if (err === 'no-speech' && isLiveMode && !panel.hidden && !isBusy) {
        showVoiceBar('No speech heard — listening again...', true);
        resumeTimer = setTimeout(startListening, 600);
      } else {
        if (!isLiveMode) hideVoiceBar();
      }
    };

    rec.onend = () => {
      const spoken = (finalTranscript || input.value || '').trim();
      isListening = false;
      recognition = null;
      syncVoiceUI();
      if (spoken && !isBusy) {
        sendMessage(spoken, { fromVoice: true });
      } else if (!isBusy && !isLiveMode) {
        hideVoiceBar();
      }
    };

    try {
      rec.start();
    } catch {
      stopAllVoice({ exitLive: true });
    }
  };

  syncVoiceUI();

  const getCsrf = () => {
    const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  };

  const getSessionId = () => {
    if (!activeSessionId) {
      activeSessionId = `vv_${USER_ID}_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
      sessionStorage.setItem(SESS_KEY, activeSessionId);
    }
    return activeSessionId;
  };

  const escapeHtml = (str) =>
    String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');

  const formatSafeMarkdown = (text) => {
    let safe = escapeHtml(text);
    // Safe markdown images ![alt](https://...)
    safe = safe.replace(/!\[([^\]]*)\]\((https:\/\/[^\s)]+)\)/g, '<img class="vv-inline-img" src="$2" alt="$1" loading="lazy">');
    // Bold **text**
    safe = safe.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    // Inline code `text`
    safe = safe.replace(/`([^`]+)`/g, '<code>$1</code>');
    // Markdown links [label](/relative-or-https)
    safe = safe.replace(/\[([^\]]+)\]\(((?:\/[^\s)]+)|(?:https:\/\/[^\s)]+))\)/g, (_, label, url) => {
      if (url.startsWith('//')) return label;
      const ext = url.startsWith('https://') ? ' target="_blank" rel="noopener noreferrer"' : '';
      return `<a href="${url}"${ext}>${label}</a>`;
    });
    safe = safe.replace(/\n/g, '<br>');
    return safe;
  };

  const isSafeNav = (path) => {
    if (!path || typeof path !== 'string') return false;
    const clean = path.trim();
    if (!clean.startsWith('/') || clean.startsWith('//') || clean.includes('..')) return false;
    return SAFE_NAV_RE.test(clean);
  };

  const navLabel = (path) => {
    if (path === '/') return 'Home';
    if (path.startsWith('/orders/')) return 'Orders';
    if (path.startsWith('/cart')) return 'Cart';
    if (path.startsWith('/checkout')) return 'Checkout';
    if (path.startsWith('/wishlist')) return 'Wishlist';
    if (path.startsWith('/auth/profile')) return 'Profile';
    if (path.startsWith('/auth/dashboard')) return 'Dashboard';
    if (path.startsWith('/products/')) return 'Product';
    if (path.startsWith('/shop')) return 'Shop';
    if (path.startsWith('/admin')) return 'Admin';
    return 'Page';
  };

  const loadCatalog = async () => {
    if (Array.isArray(catalogCache)) return catalogCache;
    try {
      const r = await fetch(PRODUCTS_URL, { credentials: 'same-origin' });
      if (!r.ok) return [];
      const data = await r.json();
      catalogCache = Array.isArray(data) ? data : [];
      return catalogCache;
    } catch {
      return [];
    }
  };

  const normalizeProduct = (p) => ({
    id: p.id,
    name: p.name || 'Product',
    price: p.price || '',
    stock: Number(p.stock || 0),
    image: (p.image && (p.image.startsWith('https://') || p.image.startsWith('/'))) ? p.image : '',
    url: `/products/${p.id}/`,
  });

  const parseMarkersAndMatchProducts = async (rawText) => {
    let navPath = null;
    const explicitIds = new Set();
    let clean = String(rawText || '').replace(NAV_TAG_RE, (_, raw) => {
      const cand = (raw || '').trim();
      if (isSafeNav(cand)) navPath = cand;
      return '';
    });
    clean = clean.replace(PROD_TAG_RE, (_, idStr) => {
      explicitIds.add(Number(idStr));
      return '';
    }).trim();

    const catalog = await loadCatalog();
    const matched = [];
    const seen = new Set();

    // First priority: explicit [[PRODUCT:<id>]] tags
    for (const pid of explicitIds) {
      const prod = catalog.find((p) => Number(p.id) === pid);
      if (prod && !seen.has(prod.id)) {
        seen.add(prod.id);
        matched.push(normalizeProduct(prod));
      }
    }

    // Automatic fallback: match mentioned product names in bot reply (shows real photos even without tags!)
    if (matched.length === 0 && catalog.length) {
      const lowered = clean.toLowerCase();
      for (const prod of catalog) {
        if (!prod.name) continue;
        const nameLower = prod.name.toLowerCase();
        if (lowered.includes(nameLower) && !seen.has(prod.id)) {
          seen.add(prod.id);
          matched.push(normalizeProduct(prod));
        }
      }
    }

    return { clean, navPath, products: matched.slice(0, 4) };
  };

  const makePlaceholderThumb = () => {
    const ph = document.createElement('span');
    ph.className = 'vv-product-thumb is-placeholder';
    ph.innerHTML = '<i class="bi bi-box-seam" aria-hidden="true"></i>';
    return ph;
  };

  const renderProductCards = (products, container) => {
    if (!Array.isArray(products) || !products.length) return;
    const list = document.createElement('div');
    list.className = 'vv-products';

    products.slice(0, 4).forEach((p) => {
      const card = document.createElement('a');
      card.className = 'vv-product-card';
      card.href = p.url || `/products/${p.id}/`;

      if (p.image) {
        const img = document.createElement('img');
        img.src = p.image;
        img.alt = p.name || 'Product';
        img.loading = 'lazy';
        img.className = 'vv-product-thumb';
        img.addEventListener('error', () => {
          img.replaceWith(makePlaceholderThumb());
        });
        card.appendChild(img);
      } else {
        card.appendChild(makePlaceholderThumb());
      }

      const info = document.createElement('div');
      info.className = 'vv-product-info';

      const nameEl = document.createElement('span');
      nameEl.className = 'vv-product-name';
      nameEl.textContent = p.name || 'Product';
      info.appendChild(nameEl);

      const meta = document.createElement('span');
      meta.className = 'vv-product-meta';
      const priceEl = document.createElement('span');
      priceEl.className = 'vv-product-price';
      priceEl.textContent = `₹${p.price}`;
      meta.appendChild(priceEl);

      const stockEl = document.createElement('span');
      stockEl.className = `vv-product-stock${p.stock > 0 ? '' : ' is-out'}`;
      stockEl.textContent = p.stock > 0 ? `${p.stock} in stock` : 'Out of stock';
      meta.appendChild(stockEl);

      info.appendChild(meta);
      card.appendChild(info);

      const arrow = document.createElement('i');
      arrow.className = 'bi bi-chevron-right vv-product-arrow';
      arrow.setAttribute('aria-hidden', 'true');
      card.appendChild(arrow);

      list.appendChild(card);
    });
    container.appendChild(list);
  };

  const scrollBottom = () => {
    body.scrollTop = body.scrollHeight;
  };

  const appendBubble = (role, text, navPath = null, products = [], isError = false) => {
    if (welcome) welcome.hidden = true;
    const isUser = role === 'user';
    const row = document.createElement('div');
    row.className = `vv-msg ${isUser ? 'is-user' : 'is-bot'}${isError ? ' is-error' : ''}`;

    const bubble = document.createElement('div');
    bubble.className = 'vv-bubble';
    if (isUser) {
      bubble.textContent = text;
    } else {
      bubble.innerHTML = formatSafeMarkdown(text);
    }
    row.appendChild(bubble);

    if (!isUser && Array.isArray(products) && products.length) {
      renderProductCards(products, row);
    }

    if (!isUser && navPath && isSafeNav(navPath)) {
      const pill = document.createElement('a');
      pill.href = navPath;
      pill.className = 'vv-nav-pill';
      pill.innerHTML = `<i class="bi bi-arrow-up-right-circle" aria-hidden="true"></i> Open ${navLabel(navPath)}`;
      row.appendChild(pill);
    }

    body.appendChild(row);
    scrollBottom();
    return row;
  };

  const appendTyping = () => {
    if (welcome) welcome.hidden = true;
    const row = document.createElement('div');
    row.className = 'vv-msg is-bot';
    const bubble = document.createElement('div');
    bubble.className = 'vv-bubble vv-typing';
    bubble.innerHTML = '<span></span><span></span><span></span>';
    row.appendChild(bubble);
    body.appendChild(row);
    scrollBottom();
    return row;
  };

  const saveMessageToDb = async (payload) => {
    if (!IS_AUTH) {
      try {
        const list = JSON.parse(sessionStorage.getItem(GUEST_HIST_KEY) || '[]');
        const next = (Array.isArray(list) ? list : []).concat([payload]).slice(-30);
        sessionStorage.setItem(GUEST_HIST_KEY, JSON.stringify(next));
      } catch {}
      return;
    }
    try {
      await fetch(HISTORY_URL, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': getCsrf(),
        },
        body: JSON.stringify({ ...payload, session_id: getSessionId() }),
      });
    } catch {}
  };

  const loadPersistedHistory = async () => {
    if (historyLoaded) return;
    historyLoaded = true;
    if (!IS_AUTH) {
      try {
        const list = JSON.parse(sessionStorage.getItem(GUEST_HIST_KEY) || '[]');
        if (Array.isArray(list) && list.length) {
          list.forEach((m) => appendBubble(m.role, m.content, m.nav_path || null, Array.isArray(m.products) ? m.products : [], !!m.is_error));
        }
      } catch {}
      return;
    }
    try {
      const r = await fetch(HISTORY_URL, { credentials: 'same-origin' });
      if (!r.ok) return;
      const data = await r.json();
      if (data.session_id) {
        activeSessionId = data.session_id;
        sessionStorage.setItem(SESS_KEY, activeSessionId);
      }
      if (Array.isArray(data.messages) && data.messages.length) {
        data.messages.forEach((m) => {
          appendBubble(
            m.role,
            m.content,
            m.nav_path || null,
            Array.isArray(m.products) ? m.products : [],
            !!m.is_error
          );
        });
      }
    } catch {}
  };

  const syncHeaderCartUI = (data) => {
    const wrapper = document.getElementById('mini-cart-wrapper');
    if (wrapper && data.mini_cart_html) wrapper.innerHTML = data.mini_cart_html;
    if (typeof data.cart_count === 'number') {
      document.querySelectorAll('.js-nav-cart-label').forEach((el) => {
        el.textContent = `Shopping Cart (${data.cart_count})`;
      });
    }
    if (window.showStoreToast && data.message) window.showStoreToast(data.message);
  };

  const handleGuestTurn = async (text) => {
    const q = text.toLowerCase();
    const catalog = await loadCatalog();

    // Match products mentioned by name or distinctive word
    const tokens = q.replace(/[^a-z0-9\s]/g, ' ').split(/\s+/).filter((w) => w.length >= 3 && !['add', 'the', 'and', 'for', 'show', 'open', 'page', 'kholo', 'dikhao', 'cart', 'mein', 'me', 'daalo', 'under', 'below', 'less', 'than', 'want', 'buy', 'order', 'please', 'pls', 'hai', 'kya', 'mere', 'my', 'all', 'products', 'product', 'items', 'with', 'price', 'prices', 'stock', 'chahiye'].includes(w));
    const matchProducts = (list) => list.filter((p) => {
      const hay = `${p.name || ''} ${p.description || ''}`.toLowerCase();
      return tokens.some((tok) => hay.includes(tok));
    });

    // 1. Add to guest session cart via Django's existing /cart/add/<id>/
    const wantsAdd = /\b(add|daalo|dalo|put|rakh)\b/.test(q) && /\b(cart|bag)\b/.test(q) || /\b(add to cart|cart mein)\b/.test(q);
    if (wantsAdd && catalog.length) {
      const matched = matchProducts(catalog);
      if (matched.length) {
        const prod = matched[0];
        const qtyMatch = q.match(/\b(\d{1,2})\b/);
        const qty = qtyMatch ? Math.max(1, Math.min(20, parseInt(qtyMatch[1], 10))) : 1;
        const fd = new FormData();
        fd.append('quantity', String(qty));
        const r = await fetch(`/cart/add/${prod.id}/`, {
          method: 'POST',
          body: fd,
          credentials: 'same-origin',
          headers: {
            'X-Requested-With': 'XMLHttpRequest',
            'X-CSRFToken': getCsrf(),
          },
        });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) {
          return { text: data.error || data.message || `Could not add ${prod.name} to cart.`, products: [normalizeProduct(prod)], navPath: null, isError: true };
        }
        syncHeaderCartUI(data);
        return {
          text: `**${prod.name}** (qty ${qty}) aapke **guest cart** mein add kar diya hai! Subtotal: **₹${data.cart_subtotal || prod.price}**.\nLogin ya checkout karte hi ye items automatically aapke account mein merge ho jayenge.`,
          products: [normalizeProduct(prod)],
          navPath: null,
        };
      }
      return {
        text: 'Kaunsa product cart mein add karna hai? Exact naam batao (jaise: `"Add Wireless Headphones to cart"`).',
        products: catalog.slice(0, 4).map(normalizeProduct),
        navPath: null,
      };
    }

    // 2. Auth-only private actions (prompt login gracefully)
    if (/\b(my orders|track|order status|profile|address|addresses|admin|low stock|cod risk|cancel order|place order|cod)\b/.test(q)) {
      const nextParam = encodeURIComponent(window.location.pathname + window.location.search);
      return {
        text: `Ye action karne ke liye **sign in** zaroori hai. Aap bina login ke **products search**, **stock check**, aur **guest cart mein add** kar sakte ho — login karte hi cart automatically merge ho jayega!`,
        products: [],
        navPath: null,
        loginUrl: `${LOGIN_URL}?next=${nextParam}`,
      };
    }

    // 3. Public page navigation
    if (/\b(kholo|open|go to|jao|le chalo|navigate|visit)\b/.test(q) || /^(cart|shop|home|wishlist|checkout|login|sign in)$/i.test(q.trim())) {
      if (q.includes('cart')) return { text: 'Cart page open kar raha hoon — login karte hi ye items aapke account mein save ho jayenge.', products: [], navPath: '/cart/' };
      if (q.includes('checkout')) return { text: 'Checkout page open kar raha hoon.', products: [], navPath: '/checkout/' };
      if (q.includes('wishlist')) return { text: 'Wishlist page open kar raha hoon.', products: [], navPath: '/wishlist/' };
      if (q.includes('login') || q.includes('sign in')) return { text: 'Login page open kar raha hoon.', products: [], navPath: `${LOGIN_URL}` };
      if (q.includes('shop')) return { text: 'Shop catalog open kar raha hoon.', products: [], navPath: '/shop/' };
      if (q.includes('home')) return { text: 'Home page open kar raha hoon.', products: [], navPath: '/' };
    }

    // 4. Product search / budget filter / browse
    if (catalog.length) {
      let filtered = catalog.filter((p) => p.available !== false);
      const priceMatch = q.match(/(?:under|below|less than|<=|budget)\s*₹?\s*([\d,]+)/);
      if (priceMatch) {
        const cap = Number(priceMatch[1].replace(/,/g, ''));
        if (!Number.isNaN(cap) && cap > 0) {
          filtered = filtered.filter((p) => Number(p.price) <= cap);
        }
      }
      if (tokens.length) {
        const byWord = matchProducts(filtered);
        if (byWord.length) filtered = byWord;
        else if (!priceMatch) {
          return {
            text: `Mujhe **"${text}"** se match karta product nahi mila. Ye available products dekho ya Shop page browse karo:`,
            products: catalog.slice(0, 4).map(normalizeProduct),
            navPath: null,
          };
        }
      }
      const shown = filtered.slice(0, 4).map(normalizeProduct);
      if (!shown.length) {
        return { text: 'Is budget mein abhi koi product available nahi mila. Thoda higher budget try karo!', products: [], navPath: null };
      }
      return {
        text: `Ye available products mile (${filtered.length} total). Kisi ko add karne ke liye bolo: **"Add [Product Name] to cart"**!`,
        products: shown,
        navPath: null,
      };
    }

    return {
      text: 'Guest mode active hai! Aap products search kar sakte ho aur guest cart mein add kar sakte ho. Full AI orders aur tracking ke liye sign in karo.',
      products: [],
      navPath: null,
    };
  };

  const getToken = async () => {
    try {
      const cached = JSON.parse(sessionStorage.getItem(TOKEN_KEY) || 'null');
      if (cached && cached.token && cached.exp && Date.now() < cached.exp) {
        return cached.token;
      }
    } catch {}
    try {
      const r = await fetch(TOKEN_URL, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'X-CSRFToken': getCsrf(),
          'Content-Type': 'application/json',
        },
      });
      if (!r.ok) return null;
      const data = await r.json();
      if (!data.token) return null;
      const ttlMs = ((data.expires_in || 900) - 180) * 1000;
      sessionStorage.setItem(TOKEN_KEY, JSON.stringify({ token: data.token, exp: Date.now() + Math.max(60000, ttlMs) }));
      return data.token;
    } catch {
      return null;
    }
  };

  const setOpen = (open) => {
    panel.hidden = !open;
    fab.setAttribute('aria-expanded', open ? 'true' : 'false');
    sessionStorage.setItem(OPEN_KEY, open ? '1' : '0');
    if (open) {
      loadPersistedHistory();
      loadCatalog();
      if (IS_AUTH) getToken();
      setTimeout(() => input && input.focus(), 50);
    } else {
      stopAllVoice({ exitLive: true });
    }
  };

  const sendMessage = async (rawText, opts = {}) => {
    const cleanText = (rawText || '').trim();
    if (!cleanText || isBusy) return;
    const fromVoice = !!opts.fromVoice;

    stopListening();
    stopSpeaking();
    if (fromVoice || isLiveMode) {
      showVoiceBar('Thinking...', false);
    }

    isBusy = true;
    sendBtn.disabled = true;
    input.value = '';

    await loadPersistedHistory();
    appendBubble('user', cleanText);
    saveMessageToDb({ role: 'user', content: cleanText });

    const typingRow = appendTyping();

    try {
      if (!IS_AUTH) {
        const reply = await handleGuestTurn(cleanText);
        typingRow.remove();
        const row = appendBubble('bot', reply.text, reply.navPath || null, reply.products || [], !!reply.isError);
        if (reply.loginUrl) {
          const pill = document.createElement('a');
          pill.href = reply.loginUrl;
          pill.className = 'vv-nav-pill';
          pill.innerHTML = '<i class="bi bi-person-check" aria-hidden="true"></i> Sign In';
          row.appendChild(pill);
        }
        saveMessageToDb({ role: 'assistant', content: reply.text, products: reply.products || [], nav_path: reply.navPath || null, is_error: !!reply.isError });
        if (reply.navPath && reply.navPath.startsWith('/')) {
          const current = window.location.pathname + window.location.search;
          if (current !== reply.navPath && current !== reply.navPath.replace(/\/$/, '')) {
            sessionStorage.setItem(OPEN_KEY, '1');
            setTimeout(() => { window.location.href = reply.navPath; }, 850);
            return;
          }
        }
        if (fromVoice || isLiveMode) {
          speakText(reply.text, () => {
            if (isLiveMode && !panel.hidden && !isBusy) {
              resumeTimer = setTimeout(startListening, 450);
            }
          });
        }
        return;
      }

      const token = await getToken();
      if (!token) {
        typingRow.remove();
        const errText = 'Session expired. Please reload the page to sign in again.';
        appendBubble('bot', errText, null, [], true);
        return;
      }

      const res = await fetch(WEBHOOK, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'sendMessage',
          sessionId: getSessionId(),
          chatInput: cleanText,
          metadata: { token },
        }),
      });

      const data = await res.json().catch(() => ({}));
      typingRow.remove();

      if (!res.ok) {
        const msg = 'Assistant abhi respond nahi kar pa raha. Please thodi der baad try karo.';
        appendBubble('bot', msg, null, [], true);
        await saveMessageToDb({ role: 'assistant', content: msg, is_error: true });
        if (!isLiveMode) hideVoiceBar();
        return;
      }

      const rawReply = data.output || data.text || data.message || 'Done!';
      const { clean, navPath, products } = await parseMarkersAndMatchProducts(rawReply);
      const display = clean || (navPath ? `${navLabel(navPath)} page open kar raha hoon...` : 'Done!');

      appendBubble('bot', display, navPath, products, false);
      await saveMessageToDb({
        role: 'assistant',
        content: display,
        products,
        nav_path: navPath,
      });

      if (navPath) {
        const current = window.location.pathname + window.location.search;
        if (current !== navPath && current !== navPath.replace(/\/$/, '')) {
          sessionStorage.setItem(OPEN_KEY, '1');
          let didNav = false;
          const navigateNow = () => {
            if (didNav) return;
            didNav = true;
            window.location.href = navPath;
          };
          if ((fromVoice || isLiveMode) && speakEnabled && hasTTS) {
            speakText(display, navigateNow);
            setTimeout(navigateNow, 2600);
          } else {
            setTimeout(navigateNow, 900);
          }
          return;
        }
      }

      if (fromVoice || isLiveMode) {
        speakText(display, () => {
          if (isLiveMode && !panel.hidden && !isBusy) {
            resumeTimer = setTimeout(startListening, 450);
          }
        });
      }
    } catch {
      typingRow.remove();
      const errText = 'Connection error. Please try again.';
      appendBubble('bot', errText, null, [], true);
      if (!isLiveMode) hideVoiceBar();
    } finally {
      isBusy = false;
      sendBtn.disabled = false;
      if (!panel.hidden && !isListening) input.focus();
    }
  };

  fab.addEventListener('click', () => setOpen(panel.hidden));
  closeBtn.addEventListener('click', () => setOpen(false));
  langBtn.addEventListener('click', () => {
    voiceLang = voiceLang === 'en-IN' ? 'hi-IN' : 'en-IN';
    localStorage.setItem(LANG_KEY, voiceLang);
    syncVoiceUI();
    if (isListening) startListening();
  });
  speakBtn.addEventListener('click', () => {
    speakEnabled = !speakEnabled;
    localStorage.setItem(SPEAK_KEY, speakEnabled ? '1' : '0');
    if (!speakEnabled) stopSpeaking();
    syncVoiceUI();
  });
  micBtn.addEventListener('click', () => {
    if (isListening) {
      stopListening();
      if (!isLiveMode) hideVoiceBar();
    } else {
      startListening();
    }
  });
  liveBtn.addEventListener('click', () => {
    if (isLiveMode) {
      stopAllVoice({ exitLive: true });
    } else {
      isLiveMode = true;
      speakEnabled = true;
      localStorage.setItem(SPEAK_KEY, '1');
      syncVoiceUI();
      startListening();
    }
  });
  voiceStopBtn.addEventListener('click', () => stopAllVoice({ exitLive: true }));
  clearBtn.addEventListener('click', async () => {
    if (isBusy) return;
    stopAllVoice({ exitLive: true });
    if (IS_AUTH) {
      try {
        await fetch(HISTORY_URL, {
          method: 'DELETE',
          credentials: 'same-origin',
          headers: { 'X-CSRFToken': getCsrf() },
        });
      } catch {}
    } else {
      sessionStorage.removeItem(GUEST_HIST_KEY);
    }
    activeSessionId = '';
    sessionStorage.removeItem(SESS_KEY);
    body.querySelectorAll('.vv-msg').forEach((el) => el.remove());
    if (welcome) welcome.hidden = false;
  });

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    sendMessage(input.value);
  });

  root.querySelectorAll('.js-vv-chip').forEach((chip) => {
    chip.addEventListener('click', () => sendMessage(chip.dataset.prompt || chip.textContent));
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !panel.hidden) setOpen(false);
  });

  if (sessionStorage.getItem(OPEN_KEY) === '1') {
    setOpen(true);
  }
})();
