// 桌面版以 `vite build --mode desktop`（.env.desktop 設定 VITE_APP_MODE=desktop）另外建置；
// 網站版建置時這個值是 false，桌面版的畫面與路由守門都不會生效。
export const isDesktop = import.meta.env.VITE_APP_MODE === 'desktop'
