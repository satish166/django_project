// ==========================================
// DOM ELEMENTS
// ==========================================
const catalogMain = document.querySelector('#catalog-main');
const catalogSection = document.querySelector('#catalog-section');
const resultsSummary = document.querySelector('#results-summary');
const categoryButtons = document.querySelectorAll('.category-option');
const minPriceInput = document.querySelector('#price-min-input');
const maxPriceInput = document.querySelector('#price-max-input');
const priceErrorEl = document.querySelector('#price-filter-error');
const applyPriceButton = document.querySelector('.btn-filter-apply');
const pricePresetButtons = document.querySelectorAll('.price-preset-chip');
const availabilityInputs = document.querySelectorAll('input[name="availability"]');
const sortSelect = document.querySelector('#sort-select');
const clearAllButton = document.querySelector('#clear-all-filters');
const headerSearchForm = document.querySelector('#header-search-form');
const searchInput = document.querySelector('#navbar-search-input');
const navCategoryDropdown = document.querySelector('#nav-categories-dropdown');
const navCategoryLinks = document.querySelectorAll(
    '#nav-categories-dropdown .dropdown-item[data-category]'
);

// ==========================================
// CATALOG STATE (INITIALIZED FROM SERVER)
// ==========================================
const initialParams = new URLSearchParams(window.location.search);

let selectedCategory =
    document.querySelector('.category-option.is-active')?.dataset.category || 'all';
let minPrice = minPriceInput ? minPriceInput.value.trim() : '';
let maxPrice = maxPriceInput ? maxPriceInput.value.trim() : '';
let selectedAvailability =
    document.querySelector('input[name="availability"]:checked')?.value || 'all';
let sortBy = sortSelect ? sortSelect.value : 'default';
let searchQuery = searchInput ? searchInput.value.trim() : '';
let currentPage = Math.max(1, Number(initialParams.get('page')) || 1);

let activeRequestController = null;
let searchDebounceTimer = null;

// ==========================================
// HELPERS
// ==========================================
function setPriceError(message) {
    if (!priceErrorEl) return;
    if (message) {
        priceErrorEl.textContent = message;
        priceErrorEl.hidden = false;
    } else {
        priceErrorEl.textContent = '';
        priceErrorEl.hidden = true;
    }
}

function detectPricePreset(minVal, maxVal) {
    if (minVal === '' && maxVal === '') return 'any';
    if ((minVal === '' || Number(minVal) === 0) && Number(maxVal) === 499.99) {
        return 'under_500';
    }
    if (Number(minVal) === 500 && Number(maxVal) === 999.99) return '500_999';
    if (Number(minVal) === 1000 && maxVal === '') return '1000_plus';
    return 'custom';
}

function syncSidebarUI() {
    categoryButtons.forEach(button => {
        const isActive = button.dataset.category === selectedCategory;
        button.classList.toggle('is-active', isActive);
        button.setAttribute('aria-checked', isActive ? 'true' : 'false');
    });

    navCategoryLinks.forEach(link => {
        link.classList.toggle('is-active', link.dataset.category === selectedCategory);
    });

    if (minPriceInput) minPriceInput.value = minPrice;
    if (maxPriceInput) maxPriceInput.value = maxPrice;

    const activePreset = detectPricePreset(minPrice, maxPrice);
    pricePresetButtons.forEach(button => {
        button.classList.toggle('is-active', button.dataset.preset === activePreset);
    });

    availabilityInputs.forEach(input => {
        input.checked = input.value === selectedAvailability;
    });

    if (sortSelect) sortSelect.value = sortBy;
    if (searchInput) searchInput.value = searchQuery;
}

function buildCatalogUrl(page) {
    const url = new URL(window.location.pathname, window.location.origin);
    if (selectedCategory && selectedCategory !== 'all') {
        url.searchParams.set('category', selectedCategory);
    }
    if (searchQuery) {
        url.searchParams.set('q', searchQuery);
    }
    if (minPrice !== '') {
        url.searchParams.set('min_price', minPrice);
    }
    if (maxPrice !== '') {
        url.searchParams.set('max_price', maxPrice);
    }
    if (selectedAvailability && selectedAvailability !== 'all') {
        url.searchParams.set('availability', selectedAvailability);
    }
    if (sortBy && sortBy !== 'default') {
        url.searchParams.set('sort', sortBy);
    }
    if (page > 1) {
        url.searchParams.set('page', String(page));
    }
    return url;
}

async function fetchCatalog(resetPage = false, options = {}) {
    const { pushState = true, scrollToCatalog = false } = options;

    if (resetPage) {
        currentPage = 1;
    }

    const currentResults = document.querySelector('#catalog-results');
    if (!currentResults) return;

    const targetUrl = buildCatalogUrl(currentPage);

    if (activeRequestController) {
        activeRequestController.abort();
    }
    activeRequestController = new AbortController();

    currentResults.classList.add('is-loading');
    currentResults.setAttribute('aria-busy', 'true');

    try {
        const response = await fetch(targetUrl.toString(), {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            signal: activeRequestController.signal,
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }

        const html = await response.text();
        const template = document.createElement('template');
        template.innerHTML = html.trim();
        const nextResults = template.content.querySelector('#catalog-results');

        if (!nextResults) {
            throw new Error('Missing #catalog-results in server response');
        }

        currentResults.replaceWith(nextResults);

        if (resultsSummary && nextResults.dataset.resultsText) {
            resultsSummary.textContent = nextResults.dataset.resultsText;
        }

        if (pushState) {
            window.history.pushState(
                {
                    category: selectedCategory,
                    q: searchQuery,
                    minPrice,
                    maxPrice,
                    availability: selectedAvailability,
                    sort: sortBy,
                    page: currentPage,
                },
                '',
                targetUrl.toString()
            );
        }

        if (scrollToCatalog && catalogSection) {
            catalogSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
    } catch (error) {
        if (error.name === 'AbortError') return;
        // Fallback to full navigation if AJAX fails
        window.location.assign(targetUrl.toString());
    }
}

function resetAllFilters() {
    selectedCategory = 'all';
    searchQuery = '';
    minPrice = '';
    maxPrice = '';
    selectedAvailability = 'all';
    sortBy = 'default';
    setPriceError('');
    syncSidebarUI();
    fetchCatalog(true);
}

// ==========================================
// SIDEBAR & TOOLBAR EVENTS
// ==========================================
categoryButtons.forEach(button => {
    button.addEventListener('click', () => {
        selectedCategory = button.dataset.category || 'all';
        syncSidebarUI();
        fetchCatalog(true);
    });
});

if (minPriceInput) {
    minPriceInput.addEventListener('input', () => setPriceError(''));
}

if (maxPriceInput) {
    maxPriceInput.addEventListener('input', () => setPriceError(''));
}

if (applyPriceButton) {
    applyPriceButton.addEventListener('click', () => {
        const rawMin = minPriceInput ? minPriceInput.value.trim() : '';
        const rawMax = maxPriceInput ? maxPriceInput.value.trim() : '';

        const parsedMin = rawMin === '' ? null : Number(rawMin);
        const parsedMax = rawMax === '' ? null : Number(rawMax);

        if (
            (parsedMin !== null && (!Number.isFinite(parsedMin) || parsedMin < 0)) ||
            (parsedMax !== null && (!Number.isFinite(parsedMax) || parsedMax < 0)) ||
            (parsedMin !== null && parsedMax !== null && parsedMin > parsedMax)
        ) {
            setPriceError('Please enter a valid price range (Min <= Max).');
            return;
        }

        setPriceError('');
        minPrice = rawMin;
        maxPrice = rawMax;
        syncSidebarUI();
        fetchCatalog(true);
    });
}

pricePresetButtons.forEach(button => {
    button.addEventListener('click', () => {
        setPriceError('');
        minPrice = button.dataset.min || '';
        maxPrice = button.dataset.max || '';
        syncSidebarUI();
        fetchCatalog(true);
    });
});

availabilityInputs.forEach(input => {
    input.addEventListener('change', () => {
        selectedAvailability = input.value;
        fetchCatalog(true);
    });
});

if (sortSelect) {
    sortSelect.addEventListener('change', () => {
        sortBy = sortSelect.value;
        fetchCatalog(true);
    });
}

if (clearAllButton) {
    clearAllButton.addEventListener('click', event => {
        event.preventDefault();
        resetAllFilters();
    });
}

// ==========================================
// SEARCH BAR (ONLY WHEN ON PLP)
// ==========================================
if (catalogMain && headerSearchForm && searchInput) {
    headerSearchForm.addEventListener('submit', event => {
        event.preventDefault();
        clearTimeout(searchDebounceTimer);
        searchQuery = searchInput.value.trim();
        fetchCatalog(true, { pushState: true, scrollToCatalog: true });
    });

    searchInput.addEventListener('input', () => {
        clearTimeout(searchDebounceTimer);
        searchDebounceTimer = setTimeout(() => {
            const nextQuery = searchInput.value.trim();
            if (nextQuery !== searchQuery) {
                searchQuery = nextQuery;
                fetchCatalog(true);
            }
        }, 300);
    });
}

if (catalogMain && navCategoryLinks.length > 0) {
    navCategoryLinks.forEach(link => {
        link.addEventListener('click', event => {
            event.preventDefault();
            selectedCategory = link.dataset.category || 'all';
            if (navCategoryDropdown) {
                navCategoryDropdown.removeAttribute('open');
            }
            syncSidebarUI();
            fetchCatalog(true, { pushState: true, scrollToCatalog: true });
        });
    });
}

// ==========================================
// DELEGATED PAGINATION & EMPTY STATE RESET
// ==========================================
if (catalogMain) {
    catalogMain.addEventListener('click', event => {
        const resetBtn = event.target.closest('#reset-filters-btn');
        if (resetBtn) {
            resetAllFilters();
            return;
        }

        const cardCategoryBtn = event.target.closest('.product-category-btn[data-category]');
        if (cardCategoryBtn) {
            selectedCategory = cardCategoryBtn.dataset.category || 'all';
            syncSidebarUI();
            fetchCatalog(true, { pushState: true, scrollToCatalog: true });
            return;
        }

        const pageLink = event.target.closest('a.page-btn[data-page]');
        if (pageLink) {
            event.preventDefault();
            const targetPage = Number(pageLink.dataset.page);
            if (Number.isInteger(targetPage) && targetPage >= 1 && targetPage !== currentPage) {
                currentPage = targetPage;
                fetchCatalog(false, { pushState: true, scrollToCatalog: true });
            }
        }
    });
}

// ==========================================
// BROWSER BACK / FORWARD SUPPORT
// ==========================================
window.addEventListener('popstate', () => {
    const params = new URLSearchParams(window.location.search);
    selectedCategory = params.get('category') || 'all';
    searchQuery = params.get('q') || '';
    minPrice = params.get('min_price') || '';
    maxPrice = params.get('max_price') || '';
    selectedAvailability = params.get('availability') || 'all';
    sortBy = params.get('sort') || 'default';
    currentPage = Math.max(1, Number(params.get('page')) || 1);
    setPriceError('');
    syncSidebarUI();
    fetchCatalog(false, { pushState: false });
});
