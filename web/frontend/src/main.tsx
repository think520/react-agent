import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import App from "./App";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </StrictMode>,
);

// M1：字体声明（Noto 100 个分片 + 3 个 @font-face）与 KaTeX 数学字体均不参与首屏关键 CSS ——
// 首帧用系统回退，异步 CSS chunk 就位后无缝接上（全部打包到本地，离线可用、零外链 CDN）。
void import("./styles/fonts.css");
void import("katex/dist/katex.min.css");
