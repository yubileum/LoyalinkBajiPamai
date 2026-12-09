// Private Apps Script entry point. Configure Script Properties on the merchant's
// own spreadsheet project. This sync is intentionally absent from doGet/doPost.
function syncOlseraOrders() {
  const config = PropertiesService.getScriptProperties();
  const required = ['OLSERA_APP_ID', 'OLSERA_SECRET_KEY', 'OLSERA_STORE_ID', 'OLSERA_SPREADSHEET_ID'];
  required.forEach(key => {
    if (!config.getProperty(key)) throw new Error('Missing Script Property: ' + key);
  });
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const doc = SpreadsheetApp.openById(config.getProperty('OLSERA_SPREADSHEET_ID'));
    const sheet = getOrCreateSheet(doc, 'OlseraOrders', ['storeId', 'orderId', 'orderNo', 'customerId', 'saleDate', 'total', 'paymentStatus']);
    const now = new Date();
    const day = date => Utilities.formatDate(date, 'Asia/Jakarta', 'yyyy-MM-dd');
    const today = day(now);
    const store = config.getProperty('OLSERA_STORE_ID');
    const cursorKey = 'OLSERA_CURSOR_' + store;
    const cursor = JSON.parse(config.getProperty(cursorKey) || 'null') || {
      start: day(new Date(now.getTime() - 86400000)), end: today, page: 1
    };
    if (cursor.page === 1) cursor.end = today;
    const entries = sheet.getDataRange().getValues();
    const index = new Map(entries.slice(1).map((row, i) => [row[0] + '/' + row[1], i + 2]));
    let token = olseraToken_(config, false);
    for (let batch = 0; batch < 8; batch++) {
      const url = 'https://api-open.olsera.co.id/api/open-api/v1/en/order/closeorder' +
        '?per_page=15&page=' + cursor.page + '&start_date=' + cursor.start + '&end_date=' + cursor.end;
      let result = olseraGet_(url, token);
      if (result.getResponseCode() === 401) {
        token = olseraToken_(config, true);
        result = olseraGet_(url, token);
      }
      const payload = olseraJson_(result);
      const orders = Array.isArray(payload.data) ? payload.data : payload.data && payload.data.data;
      if (!Array.isArray(orders)) throw new Error('Unexpected Olsera order list. Verify schema in API Test Tool.');
      for (const order of orders) {
        if (!order || order.id == null || String(order.id).trim() === '') throw new Error('Missing Olsera order ID.');
        if (order.store_id != null && String(order.store_id) !== store) throw new Error('Olsera store mismatch.');
        const key = store + '/' + order.id;
        const values = [store, order.id, order.order_no, order.customer_id, order.order_date, order.total_amount, order.payment_status]
          .map(value => value == null ? '' : String(value));
        if (values.some(value => /^[=+@]/.test(value))) throw new Error('Unexpected order field format.');
        const row = index.get(key) || sheet.getLastRow() + 1;
        sheet.getRange(row, 1, 1, values.length).setNumberFormat('@').setValues([values]);
        index.set(key, row);
      }
      SpreadsheetApp.flush();
      if (orders.length < 15) {
        // Re-read the last completed day to catch orders arriving near midnight.
        config.setProperty(cursorKey, JSON.stringify({start: cursor.end, end: today, page: 1}));
        return;
      }
      cursor.page++;
      config.setProperty(cursorKey, JSON.stringify(cursor));
    }
  } finally {
    lock.releaseLock();
  }
}

function olseraGet_(url, token) {
  return UrlFetchApp.fetch(url, {headers: {Authorization: 'Bearer ' + token, Accept: 'application/json'},
    muteHttpExceptions: true, followRedirects: false});
}

function olseraJson_(response) {
  const status = response.getResponseCode();
  if (status < 200 || status >= 300) throw new Error('Olsera HTTP ' + status);
  return JSON.parse(response.getContentText());
}

function olseraToken_(config, renew) {
  const cache = CacheService.getScriptCache();
  const key = 'olsera_access_' + config.getProperty('OLSERA_APP_ID');
  const cached = renew ? null : cache.get(key);
  if (cached) return cached;
  const response = UrlFetchApp.fetch('https://api-open.olsera.co.id/api/open-api/v1/id/token', {
    method: 'post', payload: {app_id: config.getProperty('OLSERA_APP_ID'),
      secret_key: config.getProperty('OLSERA_SECRET_KEY'), grant_type: 'secret_key'},
    muteHttpExceptions: true, followRedirects: false
  });
  const auth = olseraJson_(response);
  if (!auth.access_token) throw new Error('Olsera did not issue an access token.');
  cache.put(key, auth.access_token, Math.max(1, Math.min(21600, Number(auth.expires_in || 300) - 60)));
  return auth.access_token;
}
