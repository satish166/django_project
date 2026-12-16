(() => {
    const groups = Array.from(document.querySelectorAll('[data-pincode-group]'));
    if (!groups.length) return;

    const PIN_RE = /^\d{6}$/;

    groups.forEach((group) => {
        const pinInput = group.querySelector('[data-pincode-input]');
        const cityInput = group.querySelector('[data-city-input]');
        const stateInput = group.querySelector('[data-state-input]');
        const statusEl = group.querySelector('[data-pincode-status]');
        const endpoint = group.dataset.pincodeUrl || '/auth/pincode-lookup/';

        if (!pinInput || !cityInput || !stateInput) return;

        let debounceTimer = null;
        let lastFetchedPin = '';
        let activeController = null;

        const setStatus = (text, tone) => {
            if (!statusEl) return;
            statusEl.textContent = text;
            statusEl.classList.remove('is-loading', 'is-success', 'is-error');
            if (tone) statusEl.classList.add(tone);
        };

        const flashAutofill = (input) => {
            input.classList.remove('is-autofilled');
            void input.offsetWidth;
            input.classList.add('is-autofilled');
            setTimeout(() => input.classList.remove('is-autofilled'), 1200);
        };

        const runLookup = async () => {
            const rawPin = (pinInput.value || '').trim();
            if (!PIN_RE.test(rawPin) || rawPin === lastFetchedPin) {
                return;
            }

            if (activeController) {
                activeController.abort();
            }
            activeController = new AbortController();

            setStatus('Finding city & state...', 'is-loading');

            try {
                const url = `${endpoint}?pincode=${encodeURIComponent(rawPin)}`;
                const response = await fetch(url, {
                    method: 'GET',
                    headers: { Accept: 'application/json' },
                    credentials: 'same-origin',
                    signal: activeController.signal,
                });
                const data = await response.json();

                if (!response.ok || data.error) {
                    lastFetchedPin = '';
                    setStatus(data.error || 'Could not find city & state for this PIN.', 'is-error');
                    return;
                }

                lastFetchedPin = rawPin;
                if (data.city) {
                    cityInput.value = data.city;
                    flashAutofill(cityInput);
                }
                if (data.state) {
                    stateInput.value = data.state;
                    flashAutofill(stateInput);
                }

                const placeParts = [data.city, data.state].filter(Boolean).join(', ');
                setStatus(placeParts ? `${placeParts}` : 'PIN verified', 'is-success');
            } catch (err) {
                if (err && err.name === 'AbortError') return;
                lastFetchedPin = '';
                setStatus('Lookup unavailable — please enter city & state manually.', 'is-error');
            }
        };

        pinInput.addEventListener('input', () => {
            clearTimeout(debounceTimer);
            const val = (pinInput.value || '').trim();
            if (!val) {
                lastFetchedPin = '';
                setStatus('', '');
                return;
            }
            if (!PIN_RE.test(val)) {
                lastFetchedPin = '';
                if (val.length > 6 || /[^\d]/.test(val)) {
                    setStatus('Enter 6 numeric digits.', 'is-error');
                } else {
                    setStatus('', '');
                }
                return;
            }
            debounceTimer = setTimeout(runLookup, 180);
        });

        ['change', 'blur'].forEach((evtName) => {
            pinInput.addEventListener(evtName, () => {
                const val = (pinInput.value || '').trim();
                if (PIN_RE.test(val) && val !== lastFetchedPin) {
                    clearTimeout(debounceTimer);
                    runLookup();
                }
            });
        });

        pinInput.addEventListener('paste', () => {
            setTimeout(() => {
                const val = (pinInput.value || '').trim();
                if (PIN_RE.test(val) && val !== lastFetchedPin) {
                    clearTimeout(debounceTimer);
                    runLookup();
                }
            }, 30);
        });
    });
})();
