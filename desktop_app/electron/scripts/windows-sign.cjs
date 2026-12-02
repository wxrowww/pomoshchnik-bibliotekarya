/*
 * Подпись установщика Windows (Authenticode).
 *
 * Electron-builder вызывает этот файл, если он указан в win.signtoolOptions.sign.
 * Пока сертификата нет, файл ничего не подписывает и возвращает успех:
 * так сборка не падает, но установщик остаётся неподписанным.
 *
 * Чтобы подпись включилась, задайте переменные окружения:
 *   WIN_CERT_PFX      — путь к файлу .pfx (сертификат code signing, OV или EV)
 *   WIN_CERT_PASSWORD — пароль к .pfx
 * и установите signtool из Windows SDK (входит в PATH после установки SDK).
 */
const {execFileSync} = require('child_process');
const exists = require('fs').existsSync;

exports.default = async function sign(options) {
  const pfx = process.env.WIN_CERT_PFX;
  const password = process.env.WIN_CERT_PASSWORD || '';
  if (!pfx || !exists(pfx)) {
    console.log('[sign] Сертификат не задан (WIN_CERT_PFX) — файл не подписан:', options.path);
    return true;
  }
  const args = ['sign', '/fd', 'sha256', '/f', pfx, '/p', password,
    '/tr', 'http://timestamp.digicert.com', '/td', 'sha256'];
  if (options.hash) args.push('/as');
  args.push(options.path);
  execFileSync('signtool', args, {stdio: 'inherit'});
  return true;
};
