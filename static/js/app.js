/* ===================================================================
   FITMAN SPORTSWEAR — FRONTEND APPLICATION LOGIC (PHASE 1)
   =================================================================== */

/* ===================================================================
   0. GHI LẠI KHÁCH ĐẾN TỪ QUẢNG CÁO NÀO (để biết đơn nào do ads nào mang lại)
   Link quảng cáo Facebook cần có tham số URL, ví dụ:
   utm_source=facebook&utm_medium=paid&utm_campaign={{campaign.name}}&utm_term={{adset.name}}
   &utm_content={{ad.name}}&fm_cid={{campaign.id}}&fm_asid={{adset.id}}&fm_aid={{ad.id}}
   =================================================================== */
const AD_SOURCE_KEY = 'fitman_ad_source';
const AD_SOURCE_DAYS = 30;

/* Meta Pixel: gửi sự kiện nếu server đã gắn Pixel (META_PIXEL_ID), không thì bỏ qua. */
function fmTrack(eventName, params) {
  try {
    if (typeof window.fbq === 'function') window.fbq('track', eventName, params || {});
  } catch (e) {}
  // Ghi luôn vào hành trình khách của shop (static/js/journey.js)
  try {
    if (window.fmJourney) window.fmJourney.fromPixel(eventName, params || {});
  } catch (e) {}
}

function pixelCartParams() {
  const { totalQty, grandTotal } = calculateOrderTotals();
  return {
    content_ids: [...new Set(cartItems.map(i => i.id))],
    content_type: 'product',
    num_items: totalQty,
    value: grandTotal,
    currency: 'VND'
  };
}

function captureAdSource() {
  try {
    const q = new URLSearchParams(window.location.search);
    const src = {
      utm_source: q.get('utm_source') || '',
      utm_medium: q.get('utm_medium') || '',
      utm_campaign: q.get('utm_campaign') || '',
      utm_content: q.get('utm_content') || '',
      utm_term: q.get('utm_term') || '',
      campaign_id: q.get('fm_cid') || '',
      adset_id: q.get('fm_asid') || '',
      ad_id: q.get('fm_aid') || '',
      fbclid: q.get('fbclid') || ''
    };
    const fromAd = src.campaign_id || src.ad_id || src.utm_campaign || src.fbclid;
    if (!fromAd) return;
    src.landing_page = window.location.pathname;
    src.first_seen = new Date().toISOString();
    // Lần bấm quảng cáo gần nhất được tính (last click)
    localStorage.setItem(AD_SOURCE_KEY, JSON.stringify(src));
  } catch (e) { /* trình duyệt chặn lưu trữ: bỏ qua */ }
}

function getAdSource() {
  try {
    const raw = localStorage.getItem(AD_SOURCE_KEY);
    if (!raw) return null;
    const src = JSON.parse(raw);
    const ageDays = (Date.now() - new Date(src.first_seen).getTime()) / 86400000;
    if (!(ageDays <= AD_SOURCE_DAYS)) {
      localStorage.removeItem(AD_SOURCE_KEY);
      return null;
    }
    return src;
  } catch (e) {
    return null;
  }
}

captureAdSource();

document.addEventListener('DOMContentLoaded', () => {
  loadProducts().then(() => {
    initCatalog();
    // Từ trang riêng của mẫu: /?add=R7 thì bỏ mẫu đó vào giỏ luôn
    try {
      const addId = new URLSearchParams(window.location.search).get('add');
      if (addId && PRODUCTS.some(p => p.id === addId)) addToCart(addId);
    } catch (e) {}
  });
  initPricingCalculator();
  initSizeFinder();
  initFaqAccordion();
  initCartDrawer();
  initLightbox();
  initHeroScrollStage();
  initFeedbackStream();
});

/* ===================================================================
   1. PRODUCT CATALOG DATA & RENDERING
   =================================================================== */
// Danh sách sản phẩm lấy từ máy chủ (backend/app/data/catalog_individual.json)
// => chỉ cần sửa 1 file JSON là web và API cùng cập nhật, không còn 2 danh sách lệch nhau.
let PRODUCTS = [];

async function loadProducts() {
  try {
    const res = await fetch('/api/products');
    const data = await res.json();
    PRODUCTS = (data.products || []).map(p => ({
      id: p.id,
      name: p.name,
      category: p.category,
      categoryName: p.category_name,
      price: p.price,
      url: p.url || '',
      fabric: p.fabric,
      color: p.color,
      image: p.image,
      badge: p.badge,
      badgeColor: p.badge_color,
      desc: p.desc
    }));
  } catch (err) {
    console.error('Không tải được danh sách sản phẩm:', err);
    PRODUCTS = [];
  }
}

let currentCategory = 'all';
let currentSearch = '';
let visibleCount = 16;
const PAGE_SIZE = 16;

function initCatalog() {
  const grid = document.getElementById('productGrid');
  const tabBtns = document.querySelectorAll('.tab-btn');
  const searchInput = document.getElementById('catalogSearchInput');
  const clearBtn = document.getElementById('catalogSearchClear');
  const loadMoreBtn = document.getElementById('loadMoreBtn');
  const loadMoreContainer = document.getElementById('loadMoreContainer');
  const loadMoreText = document.getElementById('loadMoreText');

  // Update tab counters based on brand categories
  const countAll = PRODUCTS.filter(p => p.category !== 'group').length;
  const countCbum = PRODUCTS.filter(p => p.category === 'cbum').length;
  const countRaw = PRODUCTS.filter(p => p.category === 'raw').length;
  const countYoungla = PRODUCTS.filter(p => p.category === 'youngla').length;
  const countWolves = PRODUCTS.filter(p => p.category === 'wolves').length;
  const countQuan = PRODUCTS.filter(p => p.category === 'quan').length;

  const elCountAll = document.getElementById('tabCountAll');
  const elCountCbum = document.getElementById('tabCountCbum');
  const elCountRaw = document.getElementById('tabCountRaw');
  const elCountYoungla = document.getElementById('tabCountYoungla');
  const elCountWolves = document.getElementById('tabCountWolves');
  const elCountQuan = document.getElementById('tabCountQuan');

  if (elCountAll) elCountAll.textContent = countAll;
  if (elCountCbum) elCountCbum.textContent = countCbum;
  if (elCountRaw) elCountRaw.textContent = countRaw;
  if (elCountYoungla) elCountYoungla.textContent = countYoungla;
  if (elCountWolves) elCountWolves.textContent = countWolves;
  if (elCountQuan) elCountQuan.textContent = countQuan;

  if (!grid) return;

  function getFilteredProducts() {
    let list = PRODUCTS;
    if (currentCategory === 'all') {
      list = PRODUCTS.filter(p => p.category !== 'group');
    } else {
      list = PRODUCTS.filter(p => p.category === currentCategory);
    }

    if (currentSearch.trim()) {
      const q = currentSearch.toLowerCase().trim();
      list = list.filter(p => {
        return (p.name && p.name.toLowerCase().includes(q)) ||
               (p.id && p.id.toLowerCase().includes(q)) ||
               (p.color && p.color.toLowerCase().includes(q)) ||
               (p.fabric && p.fabric.toLowerCase().includes(q)) ||
               (p.desc && p.desc.toLowerCase().includes(q)) ||
               (p.categoryName && p.categoryName.toLowerCase().includes(q)) ||
               (p.category && p.category.toLowerCase().includes(q));
      });
    }
    return list;
  }

  function render() {
    const filtered = getFilteredProducts();
    const visibleProducts = filtered.slice(0, visibleCount);

    if (filtered.length === 0) {
      grid.innerHTML = `
        <div style="grid-column: 1 / -1; text-align: center; padding: 60px 20px; color: #71717A;">
          <p style="font-size: 1.2rem; font-weight: 600; margin-bottom: 8px;">Không tìm thấy sản phẩm phù hợp</p>
          <p style="font-size: 0.9rem;">Thử tìm kiếm với từ khóa khác hoặc bấm nút "Tất Cả" nhé!</p>
        </div>
      `;
      if (loadMoreContainer) loadMoreContainer.style.display = 'none';
      return;
    }

    grid.innerHTML = visibleProducts.map(p => `
      <article class="product-card" data-id="${p.id}" data-category="${p.category}">
        <div class="product-media" onclick="openLightbox('${p.image}', '${p.name.replace(/'/g, "\'")}', '${p.id}')">
          <img src="${p.image}" alt="${p.name} - Fitman Sportswear" loading="lazy" width="300" height="330" />
          <div class="product-badges">
            <span class="badge badge-${p.badgeColor || 'orange'}">${p.badge}</span>
            ${p.color ? `<span class="badge badge-dark" style="background: rgba(0,0,0,0.68); font-size: 0.72rem;">${p.color}</span>` : ''}
          </div>
        </div>
        <div class="product-body">
          <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 4px;">
            <span class="product-category">${p.categoryName}</span>
            <span class="product-code-badge" style="font-size: 0.75rem; font-weight: 700; color: #A1A1AA;">MÃ: ${p.id}</span>
          </div>
          <h3 class="product-name">${p.url ? `<a href="${p.url}" style="color: inherit; text-decoration: none;">${p.name}</a>` : p.name}</h3>
          <p class="product-meta"><strong>Vải:</strong> ${p.fabric}</p>
          <p class="product-desc" style="font-size: 0.8rem; color: #71717A; line-height: 1.4; margin-bottom: 12px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;">${p.desc || ''}</p>
          <div class="product-pricing">
            <span class="price-current">${formatMoney(p.price)}</span>
            <span class="price-unit">/ cái</span>
          </div>
          <div class="product-actions">
            <button class="btn btn-primary btn-add-cart" onclick="addToCart('${p.id}')">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z"></path><line x1="3" y1="6" x2="21" y2="6"></line><path d="M16 10a4 4 0 0 1-8 0"></path></svg>
              <span>Chọn Mua</span>
            </button>
            <button class="btn-zoom" title="Xem ảnh to" onclick="openLightbox('${p.image}', '${p.name.replace(/'/g, "\'")}', '${p.id}')">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line><line x1="11" y1="8" x2="11" y2="14"></line><line x1="8" y1="11" x2="14" y2="11"></line></svg>
            </button>
          </div>
        </div>
      </article>
    `).join('');

    if (loadMoreContainer) {
      if (visibleCount < filtered.length) {
        loadMoreContainer.style.display = 'block';
        const remaining = filtered.length - visibleCount;
        if (loadMoreText) {
          loadMoreText.textContent = `Xem Thêm Mẫu Hot (còn ${remaining} mẫu) 👇`;
        }
      } else {
        loadMoreContainer.style.display = 'none';
      }
    }
  }

  // Tab switching
  tabBtns.forEach(btn => {
    btn.addEventListener('click', () => {
      tabBtns.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      currentCategory = btn.dataset.category;
      visibleCount = PAGE_SIZE;
      render();
    });
  });

  // Search input
  if (searchInput) {
    searchInput.addEventListener('input', (e) => {
      currentSearch = e.target.value;
      visibleCount = PAGE_SIZE;
      if (clearBtn) {
        clearBtn.style.display = currentSearch ? 'block' : 'none';
      }
      render();
    });
  }

  // Clear search button
  if (clearBtn) {
    clearBtn.addEventListener('click', () => {
      if (searchInput) searchInput.value = '';
      currentSearch = '';
      clearBtn.style.display = 'none';
      visibleCount = PAGE_SIZE;
      render();
    });
  }

  // Load more button
  if (loadMoreBtn) {
    loadMoreBtn.addEventListener('click', () => {
      visibleCount += PAGE_SIZE;
      render();
    });
  }

  render();
}

/* ===================================================================
   2. INTERACTIVE PRICING COMBO CALCULATOR
   =================================================================== */
function initPricingCalculator() {
  const options = document.querySelectorAll('.calc-option');
  const resultPrice = document.getElementById('calcResultPrice');
  const resultDesc = document.getElementById('calcResultDesc');
  const resultBenefit = document.getElementById('calcResultBenefit');

  if (!options.length) return;

  const PRICING_RULES = {
    1: { price: 180000, desc: "1 áo 150.000đ + 30.000đ tiền ship COD toàn quốc", benefit: "💡 Mua từ 2 áo để nhận FREESHIP!" },
    2: { price: 300000, desc: "2 áo giá 300.000đ — MIỄN PHÍ VẬN CHUYỂN TOÀN QUỐC", benefit: "🔥 Tiết kiệm 60.000đ so với mua lẻ!" },
    3: { price: 400000, desc: "3 áo giá 400.000đ — MIỄN PHÍ VẬN CHUYỂN TOÀN QUỐC", benefit: "🔥 Thêm áo thứ 3 chỉ tốn đúng 100k!" },
    4: { price: 530000, desc: "4 áo giá 530.000đ — MIỄN PHÍ VẬN CHUYỂN TOÀN QUỐC", benefit: "🔥 Từ áo thứ 4 chỉ thêm 130k/áo!" },
    5: { price: 660000, desc: "5 áo giá 660.000đ — MIỄN PHÍ VẬN CHUYỂN TOÀN QUỐC", benefit: "🔥 Từ áo thứ 4 chỉ thêm 130k/áo + FREESHIP!" }
  };

  options.forEach(opt => {
    opt.addEventListener('click', () => {
      options.forEach(o => o.classList.remove('active'));
      opt.classList.add('active');
      const count = parseInt(opt.dataset.count, 10);
      const rule = PRICING_RULES[count] || PRICING_RULES[1];
      
      if (resultPrice) resultPrice.textContent = formatMoney(rule.price);
      if (resultDesc) resultDesc.textContent = rule.desc;
      if (resultBenefit) resultBenefit.textContent = rule.benefit;
    });
  });
}

/* ===================================================================
   3. SMART SIZE FINDER (CÓ BỤNG UP SIZE • SIZE S - XL)
   =================================================================== */
let currentRecommendedSize = 'M';
let hasBellySelected = false;

function selectBellyOption(hasBelly) {
  hasBellySelected = Boolean(hasBelly);
  const normalCard = document.getElementById('bellyOptNormalCard');
  const beerCard = document.getElementById('bellyOptBeerCard');
  const bellyText = document.getElementById('bellyStatusText');
  const normalInput = document.getElementById('bellyOptNormal');
  const beerInput = document.getElementById('bellyOptBeer');

  if (normalCard && beerCard) {
    if (hasBellySelected) {
      normalCard.classList.remove('active');
      beerCard.classList.add('active');
      if (beerInput) beerInput.checked = true;
      if (bellyText) bellyText.textContent = "Có bụng / Bụng bia (+1 Size)";
    } else {
      beerCard.classList.remove('active');
      normalCard.classList.add('active');
      if (normalInput) normalInput.checked = true;
      if (bellyText) bellyText.textContent = "Bình thường / Cơ bắp";
    }
  }

  if (typeof window.updateSizeFinderCalculation === 'function') {
    window.updateSizeFinderCalculation();
  }
}

function applyRecommendedSizeToShop() {
  if (!['S', 'M', 'L', 'XL'].includes(currentRecommendedSize)) return;
  const btn = document.getElementById('applySizeBtn');
  if (btn) {
    const originalText = btn.innerHTML;
    btn.innerHTML = `✓ Đã Chọn Size ${currentRecommendedSize}!`;
    btn.style.background = '#10B981';
    btn.style.borderColor = '#10B981';
    setTimeout(() => {
      btn.innerHTML = originalText;
      btn.style.background = '';
      btn.style.borderColor = '';
    }, 2000);
  }

  // Update existing cart items if any
  if (cartItems.length > 0) {
    cartItems.forEach(item => { item.size = currentRecommendedSize; });
    renderCart();
  }
}

function initSizeFinder() {
  const heightSlider = document.getElementById('heightSlider');
  const weightSlider = document.getElementById('weightSlider');
  const heightVal = document.getElementById('heightVal');
  const weightVal = document.getElementById('weightVal');
  const sizeOutput = document.getElementById('sizeOutput');
  const sizeAdvice = document.getElementById('sizeAdvice');
  const sizeBellyNote = document.getElementById('sizeBellyNote');

  if (!heightSlider || !weightSlider) return;

  window.updateSizeFinderCalculation = function calculateSize() {
    const h = parseInt(heightSlider.value, 10);
    const w = parseInt(weightSlider.value, 10);

    if (heightVal) heightVal.textContent = `${h} cm`;
    if (weightVal) weightVal.textContent = `${w} kg`;


    // Cùng mốc với chatbot (business_rules.tinh_size): S < 60kg, M 60-72kg, L 73-81kg, XL 82-105kg.
    // Cao dưới 1m65 hoặc có bụng thì lên 1 size (tối đa XL). Trên 105kg shop chưa có size.
    const sizeUpMap = { 'S': 'M', 'M': 'L', 'L': 'XL', 'XL': 'XL' };
    let baseSize;
    if (w < 60) baseSize = 'S';
    else if (w <= 72) baseSize = 'M';
    else if (w <= 81) baseSize = 'L';
    else baseSize = 'XL';

    let recommendedSize = baseSize;
    const reasons = [];
    if (h < 165) {
      recommendedSize = sizeUpMap[recommendedSize];
      reasons.push('cao dưới 1m65');
    }
    if (hasBellySelected) {
      recommendedSize = sizeUpMap[recommendedSize];
      reasons.push('có bụng');
    }

    let adviceText;
    let noteText = 'Form Oversize phủ mông nhẹ, che khuyết điểm bụng và lưng';
    if (w > 105) {
      recommendedSize = '—';
      adviceText = `Size lớn nhất XL mặc vừa tới 105kg, nên với ${w}kg shop chưa có size vừa. Anh nhắn Messenger để shop tư vấn thêm nhé.`;
      noteText = 'Shop chưa có size cho trên 105kg';
    } else if (reasons.length && recommendedSize !== baseSize) {
      adviceText = `Với ${h}cm và ${w}kg, size theo cân nặng là ${baseSize}; vì ${reasons.join(' và ')} nên lên Size ${recommendedSize} cho thoải mái.`;
      noteText = `✓ Đã tăng size (${baseSize} ➜ ${recommendedSize})`;
    } else {
      adviceText = `Với chiều cao ${h}cm và ${w}kg, Size ${recommendedSize} là form chuẩn đẹp nhất, tôn ngực và lưng.`;
    }

    if (sizeBellyNote) {
      const highlighted = noteText.startsWith('✓') || w > 105;
      sizeBellyNote.textContent = noteText;
      sizeBellyNote.style.color = highlighted ? '#FF7A1A' : 'var(--text-sub)';
      sizeBellyNote.style.fontWeight = highlighted ? '700' : 'normal';
    }

    currentRecommendedSize = recommendedSize;
    if (sizeOutput) sizeOutput.textContent = recommendedSize;
    if (sizeAdvice) sizeAdvice.textContent = adviceText;
  };

  heightSlider.addEventListener('input', window.updateSizeFinderCalculation);
  weightSlider.addEventListener('input', window.updateSizeFinderCalculation);
  window.updateSizeFinderCalculation();
}


/* ===================================================================
   4. FAQ ACCORDION (AEO FRIENDLY)
   =================================================================== */
function initFaqAccordion() {
  const faqItems = document.querySelectorAll('.faq-item');
  faqItems.forEach(item => {
    const btn = item.querySelector('.faq-question');
    if (!btn) return;
    btn.addEventListener('click', () => {
      const isActive = item.classList.contains('active');
      faqItems.forEach(i => i.classList.remove('active'));
      if (!isActive) item.classList.add('active');
    });
  });
}

/* ===================================================================
   5. LIGHTBOX MODAL
   =================================================================== */
function initLightbox() {
  const modal = document.getElementById('lightboxModal');
  const closeBtn = document.getElementById('lightboxClose');
  if (!modal || !closeBtn) return;

  closeBtn.addEventListener('click', closeLightbox);
  modal.addEventListener('click', (e) => {
    if (e.target === modal) closeLightbox();
  });
}

function openLightbox(src, alt, productId) {
  if (productId) {
    const prod = PRODUCTS.find(p => p.id === productId);
    fmTrack('ViewContent', {
      content_ids: [productId],
      content_name: prod ? prod.name : (alt || ''),
      content_type: 'product',
      value: prod ? prod.price : 150000,
      currency: 'VND'
    });
  }
  const modal = document.getElementById('lightboxModal');
  const img = document.getElementById('lightboxImg');
  if (modal && img) {
    img.src = src;
    img.alt = alt || 'Ảnh sản phẩm Fitman';
    modal.classList.add('active');
    document.body.style.overflow = 'hidden';
  }
}

function closeLightbox() {
  const modal = document.getElementById('lightboxModal');
  if (modal) {
    modal.classList.remove('active');
    document.body.style.overflow = '';
  }
}

/* ===================================================================
   6. SIMPLE CART DRAWER
   =================================================================== */
let cartItems = [];

function initCartDrawer() {
  const openBtn = document.getElementById('cartOpenBtn');
  const closeBtn = document.getElementById('cartCloseBtn');
  const overlay = document.getElementById('cartOverlay');
  const drawer = document.getElementById('cartDrawer');

  if (openBtn) openBtn.addEventListener('click', openCart);
  if (closeBtn) closeBtn.addEventListener('click', closeCart);
  if (overlay) overlay.addEventListener('click', closeCart);
}

function openCart(auto) {
  // auto === true: giỏ tự mở sau khi thêm mẫu (đã ghi add_to_cart), không tính là khách tự mở giỏ
  try { if (auto !== true && window.fmJourney) window.fmJourney.track('cart_open', { n: cartItems.length }); } catch (e) {}
  document.getElementById('cartOverlay')?.classList.add('active');
  document.getElementById('cartDrawer')?.classList.add('active');
  document.body.style.overflow = 'hidden';
  renderCart();
}

function closeCart() {
  document.getElementById('cartOverlay')?.classList.remove('active');
  document.getElementById('cartDrawer')?.classList.remove('active');
  document.body.style.overflow = '';
}

function addToCart(productId) {
  const prod = PRODUCTS.find(p => p.id === productId);
  if (!prod) return;

  const chosenSize = ['S', 'M', 'L', 'XL'].includes(currentRecommendedSize) ? currentRecommendedSize : 'XL';
  const existing = cartItems.find(item => item.id === productId && item.size === chosenSize);
  if (existing) {
    existing.qty += 1;
  } else {
    cartItems.push({ ...prod, qty: 1, size: chosenSize });
  }

  fmTrack('AddToCart', {
    content_ids: [prod.id],
    content_name: prod.name,
    content_type: 'product',
    value: prod.price || 150000,
    currency: 'VND'
  });

  updateCartBadge();
  openCart(true);
}

function updateCartQtyByIndex(index, delta) {
  if (!cartItems[index]) return;
  cartItems[index].qty += delta;
  if (cartItems[index].qty <= 0) {
    cartItems.splice(index, 1);
  }
  updateCartBadge();
  renderCart();
}

function updateCartItemSize(index, newSize) {
  if (!cartItems[index]) return;
  cartItems[index].size = newSize;
  renderCart();
  
  const modal = document.getElementById('quickOrderModal');
  if (modal && modal.classList.contains('active')) {
    populateQuickOrderItems();
  }
}

function applySizeToAllItems(newSize) {
  cartItems.forEach(item => { item.size = newSize; });
  currentRecommendedSize = newSize;
  renderCart();
  
  const modal = document.getElementById('quickOrderModal');
  if (modal && modal.classList.contains('active')) {
    populateQuickOrderItems();
  }
}

function updateCartBadge() {
  const totalQty = cartItems.reduce((sum, item) => sum + item.qty, 0);

  const badge = document.getElementById('cartBadge');
  if (badge) badge.textContent = totalQty;

  const floatingBadge = document.getElementById('floatingCartBadge');
  if (floatingBadge) floatingBadge.textContent = totalQty;

  const floatingBtn = document.getElementById('floatingCartBtn');
  if (floatingBtn) {
    if (totalQty > 0) {
      floatingBtn.classList.add('has-items');
    } else {
      floatingBtn.classList.remove('has-items');
    }
  }
}

function calculateOrderTotals() {
  const totalQty = cartItems.reduce((sum, item) => sum + item.qty, 0);
  let subtotal = 0;
  let shippingFee = 0;
  let grandTotal = 0;

  if (totalQty === 1) {
    subtotal = 150000;
    shippingFee = 30000;
    grandTotal = 180000;
  } else if (totalQty === 2) {
    subtotal = 300000;
    shippingFee = 0;
    grandTotal = 300000;
  } else if (totalQty === 3) {
    subtotal = 400000;
    shippingFee = 0;
    grandTotal = 400000;
  } else if (totalQty >= 4) {
    // Giống chatbot: combo 3 món 400k, từ món thứ 4 thêm 130k/món
    subtotal = 400000 + (totalQty - 3) * 130000;
    shippingFee = 0;
    grandTotal = subtotal;
  }

  return { totalQty, subtotal, shippingFee, grandTotal };
}

function renderCart() {
  const body = document.getElementById('cartBody');
  const totalElem = document.getElementById('cartTotal');
  const discountElem = document.getElementById('cartDiscountInfo');
  if (!body) return;

  const { totalQty, subtotal, shippingFee, grandTotal } = calculateOrderTotals();

  if (cartItems.length === 0) {
    body.innerHTML = `
      <div class="cart-empty" style="text-align: center; padding: 40px 16px; color: #71717A;">
        <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="#D4D4D8" stroke-width="1.5" style="margin: 0 auto;"><circle cx="9" cy="21" r="1"></circle><circle cx="20" cy="21" r="1"></circle><path d="M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6"></path></svg>
        <p style="margin-top: 12px; font-weight: 500;">Giỏ hàng của bạn đang trống</p>
        <a href="#catalog" onclick="closeCart()" class="btn btn-outline" style="margin-top: 16px; font-size: 0.85rem;">Khám phá mẫu ngay</a>
      </div>
    `;
    if (totalElem) totalElem.textContent = "0đ";
    if (discountElem) discountElem.textContent = "Thêm 2 áo để được FREESHIP";
    return;
  }

  let discountNote = "";
  if (totalQty === 1) {
    discountNote = "Phí ship 30k. Thêm 1 món nữa để được FREESHIP!";
  } else if (totalQty === 2) {
    discountNote = "🎉 Bạn được FREESHIP toàn quốc! Thêm 1 món chỉ thêm 100k!";
  } else if (totalQty === 3) {
    discountNote = "🎉 Bạn được FREESHIP toàn quốc! Combo 3 món siêu tiết kiệm!";
  } else if (totalQty >= 4) {
    discountNote = `🎉 Từ món thứ 4 chỉ thêm ${formatMoney(130000)}/món + FREESHIP toàn quốc!`;
  }

  // Check if all items currently share the same size
  const allSameSize = cartItems.length > 0 && cartItems.every(i => i.size === cartItems[0].size) ? cartItems[0].size : null;

  body.innerHTML = `
    <!-- ĐỔI SIZE NHANH TOÀN BỘ GIỎ HÀNG -->
    <div class="cart-global-size-bar">
      <span class="cart-global-size-label">📐 Đổi size cả giỏ hàng:</span>
      <div class="cart-size-pills">
        <button type="button" class="cart-size-pill ${allSameSize === 'S' ? 'active' : ''}" onclick="applySizeToAllItems('S')" title="Đổi tất cả sang Size S (<60kg)">S</button>
        <button type="button" class="cart-size-pill ${allSameSize === 'M' ? 'active' : ''}" onclick="applySizeToAllItems('M')" title="Đổi tất cả sang Size M (60-72kg)">M</button>
        <button type="button" class="cart-size-pill ${allSameSize === 'L' ? 'active' : ''}" onclick="applySizeToAllItems('L')" title="Đổi tất cả sang Size L (73-81kg)">L</button>
        <button type="button" class="cart-size-pill ${allSameSize === 'XL' ? 'active' : ''}" onclick="applySizeToAllItems('XL')" title="Đổi tất cả sang Size XL (82-105kg)">XL</button>
      </div>
    </div>

    <!-- DANH SÁCH TỪNG ÁO TRONG GIỎ -->
    <div class="cart-items-list" style="display: flex; flex-direction: column; gap: 12px;">
      ${cartItems.map((item, idx) => `
        <div style="display: flex; gap: 10px; padding-bottom: 12px; border-bottom: 1px solid #F4F4F5; align-items: flex-start;">
          <img src="${item.image}" alt="${item.name}" style="width: 58px; height: 58px; object-fit: cover; border-radius: 8px; flex-shrink: 0; margin-top: 2px;" />
          <div style="flex-grow: 1; min-width: 0;">
            <div style="display: flex; justify-content: space-between; align-items: baseline; gap: 6px;">
              <h4 style="font-size: 0.85rem; font-weight: 700; color: #18181B; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">${item.name}</h4>
              <span style="font-size: 0.82rem; color: #FF7A1A; font-weight: 800; flex-shrink: 0;">150.000đ</span>
            </div>
            
            <!-- CHỌN SIZE TRỰC TIẾP CHO TỪNG ÁO -->
            <div class="cart-item-size-wrap">
              <span class="cart-size-label">Size:</span>
              <div class="cart-size-pills">
                <button type="button" class="cart-size-pill ${item.size === 'S' ? 'active' : ''}" onclick="updateCartItemSize(${idx}, 'S')" title="Size S (<60kg)">S</button>
                <button type="button" class="cart-size-pill ${item.size === 'M' ? 'active' : ''}" onclick="updateCartItemSize(${idx}, 'M')" title="Size M (60-72kg)">M</button>
                <button type="button" class="cart-size-pill ${item.size === 'L' ? 'active' : ''}" onclick="updateCartItemSize(${idx}, 'L')" title="Size L (73-81kg)">L</button>
                <button type="button" class="cart-size-pill ${item.size === 'XL' ? 'active' : ''}" onclick="updateCartItemSize(${idx}, 'XL')" title="Size XL (82-105kg)">XL</button>
              </div>
            </div>

            <!-- TĂNG GIẢM SỐ LƯỢNG & NÚT XÓA -->
            <div style="display: flex; align-items: center; justify-content: space-between; margin-top: 6px;">
              <div style="display: flex; align-items: center; gap: 6px;">
                <button onclick="updateCartQtyByIndex(${idx}, -1)" style="width: 24px; height: 24px; background: #F4F4F5; border-radius: 4px; font-weight: bold; cursor: pointer; border: none; display: flex; align-items: center; justify-content: center; font-size: 0.95rem;">-</button>
                <span style="font-weight: 700; font-size: 0.86rem; min-width: 18px; text-align: center;">${item.qty}</span>
                <button onclick="updateCartQtyByIndex(${idx}, 1)" style="width: 24px; height: 24px; background: #F4F4F5; border-radius: 4px; font-weight: bold; cursor: pointer; border: none; display: flex; align-items: center; justify-content: center; font-size: 0.95rem;">+</button>
              </div>
              <button onclick="updateCartQtyByIndex(${idx}, -${item.qty})" style="font-size: 0.72rem; color: #A1A1AA; background: none; border: none; cursor: pointer; text-decoration: underline;" title="Xóa áo này">Xóa</button>
            </div>
          </div>
        </div>
      `).join('')}
    </div>

    <!-- KHỐI HƯỚNG DẪN SIZE NGAY TẠI GIỎ HÀNG -->
    <div class="cart-size-guide-box">
      <div class="cart-size-guide-header">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="16" x2="12" y2="12"></line><line x1="12" y1="8" x2="12.01" y2="8"></line></svg>
        <span>Gợi ý chọn Size chuẩn Form CBUM:</span>
      </div>
      <div class="cart-size-guide-grid">
        <div class="size-hint-item"><strong>Size S:</strong> &lt; 60kg</div>
        <div class="size-hint-item"><strong>Size M:</strong> 60 - 72kg</div>
        <div class="size-hint-item"><strong>Size L:</strong> 73 - 81kg</div>
        <div class="size-hint-item"><strong>Size XL:</strong> 82 - 105kg (cao dưới 1m65 hoặc có bụng thì lên 1 size)</div>
      </div>
      <div class="cart-belly-hint">
        💡 <em>Nếu anh em có bụng bia / bụng tròn, hãy chọn tăng lên 1 size (tối đa XL) để áo đứng form vai ngực và che bụng tốt nhất!</em>
      </div>
      <a href="javascript:void(0)" onclick="closeCart(); document.getElementById('size-finder')?.scrollIntoView({behavior: 'smooth'});" class="cart-size-calc-link">
        👉 Bấm vào đây để mở Máy tính đo chiều cao & cân nặng chi tiết
      </a>
    </div>
  `;

  if (totalElem) totalElem.textContent = formatMoney(grandTotal);
  if (discountElem) discountElem.textContent = discountNote;
}

function formatMoney(amount) {
  return Number(amount || 0).toLocaleString('vi-VN') + 'đ';
}

function proceedToCheckout() {
  openQuickOrderModal();
}

/* ===================================================================
   FAST CHECKOUT MODAL HANDLERS
   =================================================================== */
let currentPaymentMethod = 'COD';

function populateQuickOrderItems() {
  const listElem = document.getElementById('quickOrderItemsList');
  if (listElem) {
    listElem.innerHTML = cartItems.map((item, idx) => `
      <div style="display: flex; gap: 10px; align-items: center; background: #FFFFFF; padding: 10px 12px; border-radius: 8px; border: 1px solid #E4E4E7;">
        <img src="${item.image}" alt="${item.name}" style="width: 48px; height: 48px; object-fit: cover; border-radius: 6px; flex-shrink: 0;" />
        <div style="flex-grow: 1; min-width: 0;">
          <div style="font-size: 0.85rem; font-weight: 700; color: #18181B; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-bottom: 4px;">${item.name}</div>
          <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;">
            <div style="display: flex; align-items: center; gap: 4px;">
              <span style="font-size: 0.72rem; color: #71717A; font-weight: 700;">Size:</span>
              <div class="cart-size-pills">
                <button type="button" class="cart-size-pill ${item.size === 'S' ? 'active' : ''}" onclick="updateCartItemSize(${idx}, 'S')" title="Size S (<60kg)">S</button>
                <button type="button" class="cart-size-pill ${item.size === 'M' ? 'active' : ''}" onclick="updateCartItemSize(${idx}, 'M')" title="Size M (60-72kg)">M</button>
                <button type="button" class="cart-size-pill ${item.size === 'L' ? 'active' : ''}" onclick="updateCartItemSize(${idx}, 'L')" title="Size L (73-81kg)">L</button>
                <button type="button" class="cart-size-pill ${item.size === 'XL' ? 'active' : ''}" onclick="updateCartItemSize(${idx}, 'XL')" title="Size XL (82-105kg)">XL</button>
              </div>
            </div>
            <span style="font-size: 0.75rem; color: #71717A; font-weight: 600;">SL: <strong>x${item.qty}</strong></span>
          </div>
        </div>
      </div>
    `).join('');
  }
}

function selectPaymentMethod(method) {
  currentPaymentMethod = method;

  const tabs = {
    'COD': document.getElementById('payTabCod'),
    'TECHCOMBANK': document.getElementById('payTabTechcom'),
    'MOMO': document.getElementById('payTabMomo')
  };
  const details = {
    'COD': document.getElementById('payDetailsCod'),
    'TECHCOMBANK': document.getElementById('payDetailsTechcom'),
    'MOMO': document.getElementById('payDetailsMomo')
  };

  Object.keys(tabs).forEach(k => {
    if (tabs[k]) {
      if (k === method) tabs[k].classList.add('active');
      else tabs[k].classList.remove('active');
    }
  });

  Object.keys(details).forEach(k => {
    if (details[k]) {
      details[k].style.display = (k === method) ? 'block' : 'none';
    }
  });
}

function openQuickOrderModal() {
  if (cartItems.length === 0) {
    alert("Giỏ hàng của bạn đang trống! Vui lòng chọn ít nhất 1 sản phẩm để đặt hàng.");
    return;
  }
  fmTrack('InitiateCheckout', pixelCartParams());
  closeCart();

  const { totalQty, subtotal, shippingFee, grandTotal } = calculateOrderTotals();

  // Populate items list
  populateQuickOrderItems();

  // Populate summary
  const qtyElem = document.getElementById('quickOrderQty');
  const subtotalElem = document.getElementById('quickOrderSubtotal');
  const shippingElem = document.getElementById('quickOrderShipping');
  const grandTotalElem = document.getElementById('quickOrderGrandTotal');
  const tcbAmountElem = document.getElementById('tcbAmountText');
  const qrImgElem = document.getElementById('quickOrderVietqrImg');

  if (qtyElem) qtyElem.textContent = totalQty;
  if (subtotalElem) subtotalElem.textContent = formatMoney(subtotal);
  if (shippingElem) {
    shippingElem.textContent = shippingFee === 0 ? "0đ (Freeship toàn quốc)" : "30.000đ";
    shippingElem.style.color = shippingFee === 0 ? "#10B981" : "#18181B";
  }
  if (grandTotalElem) grandTotalElem.textContent = formatMoney(grandTotal);

  if (tcbAmountElem) {
    tcbAmountElem.textContent = formatMoney(grandTotal);
    tcbAmountElem.setAttribute('data-raw', grandTotal);
  }

  // Update Techcombank QR code
  if (qrImgElem) {
    const qrUrl = `https://img.vietqr.io/image/TCB-3386111168-compact2.png?amount=${grandTotal}&addInfo=FITMAN%20ORDER&accountName=HO%20KINH%20DOANH%20CUA%20HANG%20FITMAN`;
    qrImgElem.src = qrUrl;
  }

  selectPaymentMethod('COD');

  const modal = document.getElementById('quickOrderModal');
  if (modal) {
    modal.classList.add('active');
    document.body.style.overflow = 'hidden';
  }
}

function closeQuickOrderModal() {
  const modal = document.getElementById('quickOrderModal');
  if (modal) {
    modal.classList.remove('active');
    document.body.style.overflow = '';
  }
}

function copyText(text, btnElem) {
  if (!text) return;
  navigator.clipboard.writeText(text).then(() => {
    if (btnElem) {
      const orig = btnElem.textContent;
      btnElem.textContent = "✓ Đã chép!";
      setTimeout(() => { btnElem.textContent = orig; }, 1800);
    }
  }).catch(() => {
    alert(`Đã sao chép: ${text}`);
  });
}

async function submitQuickOrder(event) {
  event.preventDefault();

  if (cartItems.length === 0) {
    alert("Giỏ hàng của bạn đang trống!");
    return;
  }

  const nameInput = document.getElementById('quickOrderName');
  const phoneInput = document.getElementById('quickOrderPhone');
  const addressInput = document.getElementById('quickOrderAddress');
  const noteInput = document.getElementById('quickOrderNote');
  const submitBtn = document.getElementById('quickOrderSubmitBtn');
  const statusMsg = document.getElementById('quickOrderStatusMessage');

  const customerName = nameInput ? nameInput.value.trim() : '';
  const customerPhone = phoneInput ? phoneInput.value.trim() : '';
  const shippingAddress = addressInput ? addressInput.value.trim() : '';
  const note = noteInput ? noteInput.value.trim() : '';

  if (!customerName || !customerPhone || !shippingAddress) {
    alert("Vui lòng điền đầy đủ Họ tên, Số điện thoại và Địa chỉ giao hàng!");
    return;
  }

  const { grandTotal } = calculateOrderTotals();

  const payload = {
    customer_name: customerName,
    customer_phone: customerPhone,
    shipping_address: shippingAddress,
    payment_method: currentPaymentMethod,
    items: cartItems.map(i => ({
      id: i.id,
      name: i.name,
      size: i.size || 'L',
      qty: i.qty,
      price: 150000,
      image: i.image
    })),
    total_amount: grandTotal,
    ad_source: getAdSource(),
    journey: (window.fmJourney && window.fmJourney.ids()) || null,
    note: note
  };

  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.innerHTML = "⏳ Đang tạo đơn hàng...";
  }

  try {
    const res = await fetch('/api/quick-order', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const data = await res.json();

    if (data.success && data.order_id) {
      // Clear cart
      cartItems = [];
      updateCartBadge();
      renderCart();
      closeQuickOrderModal();

      // Redirect immediately to Thank You & Tracking page
      try { sessionStorage.setItem('fm_order_phone_' + data.order_id, customerPhone); } catch (e) {}
      window.location.href = `/thank-you.html?order_id=${encodeURIComponent(data.order_id)}`;
    } else {
      if (statusMsg) {
        statusMsg.style.display = 'block';
        statusMsg.style.background = '#FEE2E2';
        statusMsg.style.color = '#B91C1C';
        statusMsg.textContent = data.error || "Đặt hàng thất bại. Vui lòng kiểm tra lại thông tin!";
      }
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.innerHTML = "🚀 XÁC NHẬN ĐẶT HÀNG NGAY";
      }
    }
  } catch (err) {
    console.error("Error submitting quick order:", err);
    if (statusMsg) {
      statusMsg.style.display = 'block';
      statusMsg.style.background = '#FEE2E2';
      statusMsg.style.color = '#B91C1C';
      statusMsg.textContent = "Không thể kết nối máy chủ. Vui lòng kiểm tra mạng hoặc thử lại!";
    }
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = "🚀 XÁC NHẬN ĐẶT HÀNG NGAY";
    }
  }
}


/* ===================================================================
   7. CUSTOM DESIGN STUDIO LOGIC
   =================================================================== */
let studioState = {
  color: '#FFFFFF',
  colorName: 'Trắng Tinh',
  colorBorder: '#D4D4D8',
  size: 'M',
  side: 'front', // 'front' | 'back'
  artUrl: '/static/brand/logo_icon.png',
  artName: 'Tạ Cam Fitman',
  placementClass: 'placement-center-chest',
  placementName: 'Giữa Ngực',
  price: 190000,
  orderCode: 'FITMAN' + Math.floor(1000 + Math.random() * 9000)
};

function selectShirtColor(hex, name, border, elem) {
  studioState.color = hex;
  studioState.colorName = name;
  studioState.colorBorder = border;

  // Cập nhật SVG path
  const baseShape = document.getElementById('shirtBaseShape');
  const collar = document.getElementById('shirtCollar');
  if (baseShape) {
    baseShape.setAttribute('fill', hex);
    baseShape.setAttribute('stroke', border);
  }
  if (collar) {
    if (hex === '#18181B' || hex === '#534B3C' || hex === '#3B443B' || hex === '#71717A') {
      collar.setAttribute('fill', hex);
      collar.setAttribute('stroke', border);
    } else {
      collar.setAttribute('fill', '#E4E4E7');
      collar.setAttribute('stroke', '#A1A1AA');
    }
  }

  // Active class
  document.querySelectorAll('.swatch-item').forEach(el => el.classList.remove('active'));
  if (elem) elem.classList.add('active');
}

function switchShirtSide(side) {
  studioState.side = side;
  const frontBtn = document.getElementById('flipFrontBtn');
  const backBtn = document.getElementById('flipBackBtn');
  const collar = document.getElementById('shirtCollar');

  if (side === 'front') {
    frontBtn?.classList.add('active');
    backBtn?.classList.remove('active');
    if (collar) collar.style.display = 'block';
  } else {
    backBtn?.classList.add('active');
    frontBtn?.classList.remove('active');
    if (collar) collar.style.display = 'none'; // Mặt sau áo
  }

  updateStageViewingText();
}

function selectStudioSize(size, elem) {
  studioState.size = size;
  document.querySelectorAll('.size-btn').forEach(el => el.classList.remove('active'));
  if (elem) elem.classList.add('active');
}

function switchArtTab(tab) {
  const libBtn = document.getElementById('tabLibraryBtn');
  const upBtn = document.getElementById('tabUploadBtn');
  const libBox = document.getElementById('artLibraryBox');
  const upBox = document.getElementById('artUploadBox');

  if (tab === 'library') {
    libBtn?.classList.add('active');
    upBtn?.classList.remove('active');
    if (libBox) libBox.style.display = 'grid';
    if (upBox) upBox.style.display = 'none';
  } else {
    upBtn?.classList.add('active');
    libBtn?.classList.remove('active');
    if (libBox) libBox.style.display = 'none';
    if (upBox) upBox.style.display = 'block';
  }
}

function selectStudioArtwork(url, name, elem) {
  studioState.artUrl = url;
  studioState.artName = name;
  const overlayImg = document.getElementById('overlayArtworkImg');
  if (overlayImg) {
    overlayImg.src = url;
    overlayImg.alt = name;
  }
  document.querySelectorAll('.art-card').forEach(el => el.classList.remove('active'));
  if (elem) elem.classList.add('active');
}

function handleCustomFileUpload(event) {
  const file = event.target.files?.[0];
  if (!file) return;

  if (file.size > 10 * 1024 * 1024) {
    alert("Vui lòng tải file ảnh dưới 10MB!");
    return;
  }

  const reader = new FileReader();
  reader.onload = function(e) {
    const dataUrl = e.target.result;
    studioState.artUrl = dataUrl;
    studioState.artName = `Custom: ${file.name}`;
    const overlayImg = document.getElementById('overlayArtworkImg');
    if (overlayImg) {
      overlayImg.src = dataUrl;
      overlayImg.alt = file.name;
    }
  };
  reader.readAsDataURL(file);
}

function selectPlacement(placementClass, side, name, elem) {
  studioState.placementClass = placementClass;
  studioState.placementName = name;

  if (side !== studioState.side) {
    switchShirtSide(side);
  }

  const overlay = document.getElementById('printOverlay');
  if (overlay) {
    overlay.className = 'print-overlay-zone ' + placementClass;
  }

  document.querySelectorAll('.place-btn').forEach(el => el.classList.remove('active'));
  if (elem) elem.classList.add('active');

  updateStageViewingText();
}

function updateStageViewingText() {
  const textElem = document.getElementById('stageViewingText');
  if (textElem) {
    const sideStr = studioState.side === 'front' ? 'Mặt Trước' : 'Mặt Sau';
    textElem.textContent = `${sideStr} • ${studioState.placementName}`;
  }
}

async function openVietQRModal() {
  studioState.orderCode = 'FITMAN' + Math.floor(1000 + Math.random() * 9000);
  const modal = document.getElementById('vietqrModal');
  const qrImg = document.getElementById('vietqrImage');
  const bankAccNo = document.getElementById('bankAccNo');
  const bankAmount = document.getElementById('bankAmount');
  const bankMemo = document.getElementById('bankMemo');

  try {
    const res = await fetch(`/api/payment/vietqr?amount=${studioState.price}&memo=${encodeURIComponent(studioState.orderCode)}`);
    if (res.ok) {
      const data = await res.json();
      if (qrImg) qrImg.src = data.qr_image_url;
      if (bankAccNo) bankAccNo.textContent = data.account_no;
      if (bankAmount) bankAmount.textContent = formatMoney(data.amount);
      if (bankMemo) bankMemo.textContent = data.memo;
    }
  } catch (err) {
    console.error("Lỗi lấy thông tin VietQR:", err);
  }

  if (modal) {
    modal.classList.add('active');
    document.body.style.overflow = 'hidden';
  }
}

function closeVietQRModal() {
  const modal = document.getElementById('vietqrModal');
  if (modal) {
    modal.classList.remove('active');
    document.body.style.overflow = '';
  }
}

async function submitCustomOrder(event) {
  event.preventDefault();
  const name = document.getElementById('custNameInput')?.value.trim();
  const phone = document.getElementById('custPhoneInput')?.value.trim();
  const address = document.getElementById('custAddressInput')?.value.trim();
  const note = document.getElementById('custNoteInput')?.value.trim();
  const statusMsg = document.getElementById('orderStatusMessage');
  const submitBtn = document.getElementById('submitOrderBtn');

  if (!name || !phone || !address) {
    alert("Vui lòng điền đầy đủ họ tên, số điện thoại và địa chỉ nhận hàng!");
    return;
  }

  const payload = {
    ten_khach_hang: name,
    so_dien_thoai: phone,
    dia_chi: address,
    mau_ao: studioState.colorName,
    size_ao: studioState.size,
    vi_tri_in: `${studioState.side === 'front' ? 'Mặt Trước' : 'Mặt Sau'} - ${studioState.placementName}`,
    ten_mau_in: studioState.artName,
    anh_in_url: studioState.artUrl.startsWith('data:') ? '' : studioState.artUrl,
    // Ảnh khách tự tải lên: gửi file gốc để xưởng in nhận được (máy chủ lưu và chuyển qua Telegram)
    anh_in_base64: studioState.artUrl.startsWith('data:') ? studioState.artUrl : '',
    tong_tien: studioState.price,
    ad_source: getAdSource(),
    ghi_chu: `[Mã CK: ${studioState.orderCode}] ${note}`
  };

  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = 'Đang xử lý đơn hàng...';
  }

  try {
    const res = await fetch('/api/custom-order', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const result = await res.json();

    if (statusMsg) {
      statusMsg.style.display = 'block';
      if (result.success) {
        statusMsg.style.background = '#ECFDF5';
        statusMsg.style.color = '#065F46';
        statusMsg.style.border = '1px solid #A7F3D0';
        statusMsg.innerHTML = `
          <strong>🎉 Đã nhận đơn hàng thành công! (Mã #${result.order_number || result.order_id})</strong><br/>
          Cảm ơn bạn! Xưởng in Fitman sẽ kiểm tra chuyển khoản và liên hệ qua số <strong>${phone}</strong> để xác nhận và in áo ngay!
        `;
        if (submitBtn) {
          submitBtn.textContent = '✅ Đơn Hàng Đã Gửi Thành Công';
          submitBtn.style.background = '#10B981';
        }
      } else {
        statusMsg.style.background = '#FEF2F2';
        statusMsg.style.color = '#991B1B';
        statusMsg.style.border = '1px solid #FECACA';
        statusMsg.textContent = 'Có lỗi xảy ra: ' + (result.error || 'Vui lòng thử lại sau.');
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = '✅ Tôi Đã Chuyển Khoản & Xác Nhận Đơn Hàng';
        }
      }
    }
  } catch (err) {
    console.error(err);
    if (statusMsg) {
      statusMsg.style.display = 'block';
      statusMsg.style.background = '#FEF2F2';
      statusMsg.style.color = '#991B1B';
      statusMsg.textContent = 'Lỗi kết nối máy chủ. Vui lòng thử lại hoặc liên hệ hotline.';
    }
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = '✅ Tôi Đã Chuyển Khoản & Xác Nhận Đơn Hàng';
    }
  }
}

/* ===================================================================
   HERO SCROLL-DRIVEN SHOWCASE STAGE (ALTERNATING FLY-UP)
   =================================================================== */
function initHeroScrollStage() {
  const container = document.getElementById('heroStageContainer');
  const colLeft = document.getElementById('heroColLeft');
  const colRight = document.getElementById('heroColRight');
  const cards = document.querySelectorAll('.hero-shirt-card');

  if (!container || !colLeft || !colRight || !cards.length) return;

  // Staggered initial entrance for hero presentation
  setTimeout(() => {
    const card1 = document.querySelector('.hero-shirt-card[data-order="1"]');
    if (card1) card1.classList.add('is-visible');
  }, 80);

  setTimeout(() => {
    const card2 = document.querySelector('.hero-shirt-card[data-order="2"]');
    if (card2) card2.classList.add('is-visible');
  }, 260);

  // Progressive scroll thresholds for alternating Left -> Right reveal:
  // Card 1: 0px (Left - CBUM 01)
  // Card 2: 20px (Right - CBUM 02)
  // Card 3: 65px (Left - RAW R1)
  // Card 4: 120px (Right - YoungLA YL11)
  // Card 5: 180px (Left - Wolves W1)
  // Card 6: 240px (Right - RAW R6)
  const CARD_THRESHOLDS = {
    '1': 0,
    '2': 20,
    '3': 65,
    '4': 120,
    '5': 180,
    '6': 240
  };

  let ticking = false;

  function updateStage() {
    const scrollY = window.scrollY || window.pageYOffset || 0;

    // Toggle badge fade when visitor scrolls down
    container.classList.toggle('scrolled', scrollY > 40);

    // Dual-column parallax gliding upwards as visitor scrolls down
    const maxLift = 260;
    const liftL = Math.min(scrollY * 0.45, maxLift);
    const liftR = Math.min(scrollY * 0.58, maxLift);

    colLeft.style.transform = `translateY(-${liftL}px)`;
    colRight.style.transform = `translateY(-${liftR}px)`;

    // Staggered alternating fly-up trigger
    cards.forEach(card => {
      const order = card.getAttribute('data-order');
      const thresh = CARD_THRESHOLDS[order] !== undefined ? CARD_THRESHOLDS[order] : 100;

      if (scrollY >= thresh) {
        card.classList.add('is-visible');
      } else if (order !== '1' && scrollY < thresh - 15) {
        // Tucks back down smoothly if user scrolls back to the very top
        card.classList.remove('is-visible');
      }
    });
  }

  function onScroll() {
    if (!ticking) {
      window.requestAnimationFrame(() => {
        updateStage();
        ticking = false;
      });
      ticking = true;
    }
  }

  window.addEventListener('scroll', onScroll, { passive: true });
  updateStage();
}

/* ===================================================================
   CUSTOMER FEEDBACK STREAM (80 REAL FIT CHECKS)
   =================================================================== */
async function initFeedbackStream() {
  const track1 = document.getElementById('feedbackTrack1');
  const track2 = document.getElementById('feedbackTrack2');
  const track3 = document.getElementById('feedbackTrack3');

  if (!track1 || !track2 || !track3) return;

  try {
    const res = await fetch('/static/feedback/feedbacks.json');
    const items = await res.json();
    if (!items || !items.length) return;

    // Chia đều ảnh thành 3 dải (thứ tự trong feedbacks.json đã xáo để ảnh giống nhau không đứng gần)
    const per = Math.ceil(items.length / 3);
    const slice1 = items.slice(0, per);
    const slice2 = items.slice(per, per * 2);
    const slice3 = items.slice(per * 2);

    function renderTrack(trackElem, list) {
      // Duplicate list for smooth seamless infinite loop
      const fullList = list.concat(list);
      const html = fullList.map((item) => `
        <div class="feedback-card" onclick="openLightbox('${item.image}', 'Feedback khách hàng Fitman')" title="Bấm vào để xem ảnh phóng to">
          <img src="${item.image}" alt="Feedback thực tế khách hàng Fitman" loading="lazy" />
        </div>
      `).join('');
      trackElem.innerHTML = html;
    }

    renderTrack(track1, slice1);
    renderTrack(track2, slice2);
    renderTrack(track3, slice3);
  } catch (err) {
    console.warn('Feedback stream load error:', err);
  }
}


