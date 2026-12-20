function svgToDataUrl(svg: string): string {
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg.trim())}`;
}

export const ARTWORK_CARTOON_BEARD = svgToDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="600" viewBox="0 0 400 600">
  <defs>
    <linearGradient id="bg1" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#050607"/>
      <stop offset="100%" stop-color="#111214"/>
    </linearGradient>
  </defs>
  <rect width="400" height="600" fill="url(#bg1)"/>
  <!-- Neck & shoulders -->
  <path d="M168 415 L170 495 L265 495 L252 405 Z" fill="#d9a581" stroke="#0c0c0d" stroke-width="4"/>
  <path d="M125 600 C130 510 155 480 218 480 C285 480 315 518 320 600 Z" fill="#17181b" stroke="#080809" stroke-width="5"/>
  <!-- Ear -->
  <ellipse cx="242" cy="312" rx="18" ry="28" fill="#d49e7a" stroke="#0d0d0e" stroke-width="4"/>
  <!-- Face profile -->
  <path d="M122 250 L108 296 L124 304 L118 336 L128 358 L142 385 L235 415 L255 310 L238 232 Z" fill="#e2b08b" stroke="#0d0d0e" stroke-width="4" stroke-linejoin="round"/>
  <!-- Beard -->
  <path d="M122 332 C125 385 154 422 215 416 C250 412 260 365 256 320 L234 335 C225 360 198 366 172 355 C154 348 142 334 122 332 Z" fill="#231c18" stroke="#0d0d0e" stroke-width="4"/>
  <path d="M122 330 Q145 322 162 334" fill="none" stroke="#111" stroke-width="4" stroke-linecap="round"/>
  <!-- Eye & Glasses -->
  <ellipse cx="145" cy="278" rx="16" ry="12" fill="#f5f5f5" stroke="#0d0d0e" stroke-width="4"/>
  <circle cx="140" cy="279" r="3.5" fill="#111"/>
  <rect x="120" y="262" width="46" height="32" rx="8" fill="none" stroke="#171719" stroke-width="4.5"/>
  <line x1="166" y1="276" x2="225" y2="288" stroke="#171719" stroke-width="4.5"/>
  <!-- Beanie -->
  <path d="M124 246 C125 186 184 122 266 122 C312 122 332 162 318 228 L302 262 Z" fill="#1e2024" stroke="#080809" stroke-width="5"/>
  <path d="M116 248 C154 205 245 215 312 258 L300 295 C235 258 152 248 112 280 Z" fill="#17181c" stroke="#080809" stroke-width="5"/>
  <text x="128" y="268" fill="#dfe2e7" font-family="sans-serif" font-weight="700" font-size="18" transform="rotate(-12 128 268)">IH</text>
</svg>
`);

export const ARTWORK_MONO_PORTRAIT = svgToDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="600" viewBox="0 0 400 600">
  <defs>
    <radialGradient id="rim" cx="28%" cy="46%" r="55%">
      <stop offset="0%" stop-color="#d4d6d9" stop-opacity="0.9"/>
      <stop offset="35%" stop-color="#3c3e42" stop-opacity="0.55"/>
      <stop offset="100%" stop-color="#030304" stop-opacity="1"/>
    </radialGradient>
    <linearGradient id="rimEdge" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#f3f4f6"/>
      <stop offset="18%" stop-color="#7c7f85"/>
      <stop offset="55%" stop-color="#141517"/>
      <stop offset="100%" stop-color="#030304"/>
    </linearGradient>
  </defs>
  <rect width="400" height="600" fill="#030304"/>
  <ellipse cx="140" cy="290" rx="140" ry="210" fill="url(#rim)" opacity="0.35"/>
  <!-- Silhouette profile with stark photographic rim light -->
  <path d="M126 246 C132 178 190 120 272 124 C318 126 332 182 310 264 L294 345 L268 425 L292 600 L125 600 L146 472 L152 405 L126 368 L119 336 L124 304 L108 296 L123 256 Z" fill="url(#rimEdge)"/>
  <!-- Subtle knit texture lines on beanie -->
  <path d="M126 244 C170 202 245 215 305 256" fill="none" stroke="#8f9399" stroke-width="2" opacity="0.55"/>
  <path d="M122 254 C166 212 242 225 302 266" fill="none" stroke="#54575c" stroke-width="2" opacity="0.55"/>
  <!-- Glasses rim gleam -->
  <path d="M124 275 L162 277 L210 287" fill="none" stroke="#e4e6eb" stroke-width="3" opacity="0.8"/>
  <rect x="122" y="265" width="38" height="24" rx="6" fill="none" stroke="#b5b8be" stroke-width="2.5" opacity="0.7"/>
  <!-- Beard highlights -->
  <path d="M122 332 Q132 365 154 396" fill="none" stroke="#cfd2d8" stroke-width="3" opacity="0.65"/>
</svg>
`);

export const ARTWORK_SUIT_IVY = svgToDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500" viewBox="0 0 500 500">
  <defs>
    <linearGradient id="wall" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#3c4237"/>
      <stop offset="100%" stop-color="#272b24"/>
    </linearGradient>
  </defs>
  <rect width="500" height="500" fill="url(#wall)"/>
  <!-- Stone staircase / window grate background -->
  <rect x="120" y="90" width="260" height="410" fill="#2d3129" stroke="#1e211b" stroke-width="4"/>
  <g stroke="#22251f" stroke-width="8">
    <line x1="130" y1="220" x2="370" y2="220"/>
    <line x1="130" y1="265" x2="370" y2="265"/>
    <line x1="130" y1="310" x2="370" y2="310"/>
    <line x1="130" y1="355" x2="370" y2="355"/>
    <line x1="130" y1="400" x2="370" y2="400"/>
  </g>
  <!-- Ivy leaves left and right -->
  <g fill="#455f31" stroke="#223018" stroke-width="2.5">
    <circle cx="48" cy="60" r="34"/><circle cx="95" cy="95" r="28"/><circle cx="38" cy="140" r="36"/>
    <circle cx="88" cy="185" r="30"/><circle cx="44" cy="240" r="34"/><circle cx="92" cy="295" r="28"/>
    <circle cx="410" cy="70" r="32"/><circle cx="458" cy="120" r="38"/><circle cx="418" cy="175" r="28"/>
    <circle cx="462" cy="235" r="36"/><circle cx="425" cy="290" r="26"/>
  </g>
  <g fill="#5b7a3f" stroke="#26361a" stroke-width="2">
    <circle cx="66" cy="80" r="20"/><circle cx="52" cy="168" r="22"/><circle cx="68" cy="266" r="20"/>
    <circle cx="436" cy="94" r="20"/><circle cx="442" cy="204" r="22"/>
  </g>
  <!-- Character in blue blazer & grey trousers -->
  <path d="M214 26 L214 68 L286 68 L286 26 Z" fill="#e5b899" stroke="#181a1f" stroke-width="3"/>
  <path d="M206 18 C206 44 294 44 294 18 Z" fill="#4f3728" stroke="#181a1f" stroke-width="3"/>
  <path d="M174 72 L214 58 L286 58 L328 72 L352 248 L314 256 L298 140 L292 265 L204 265 L198 140 L182 256 L144 248 Z" fill="#2c3e66" stroke="#141824" stroke-width="3.5"/>
  <!-- Shirt & Olive Tie -->
  <polygon points="222,58 278,58 250,185" fill="#f1f3f5" stroke="#181a1f" stroke-width="2.5"/>
  <polygon points="243,66 257,66 262,188 250,206 238,188" fill="#5e724f" stroke="#181a1f" stroke-width="2.5"/>
  <!-- Pocket square -->
  <polygon points="274,132 292,126 290,140 274,140" fill="#a8323e"/>
  <!-- Trousers -->
  <path d="M205 262 L292 262 L288 498 L252 498 L248 330 L242 498 L202 498 Z" fill="#4f4944" stroke="#141517" stroke-width="3.5"/>
</svg>
`);

export const ARTWORK_RM_REF = svgToDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="600" viewBox="0 0 400 600">
  <rect width="400" height="600" fill="#f8f9fa"/>
  <!-- Left tall spiky-hair scientist -->
  <g transform="translate(36, 40)">
    <!-- Spiky cyan hair -->
    <polygon points="75,5 96,40 128,15 112,58 148,54 118,86 144,108 106,112 42,110 10,94 35,72 12,42 48,46 44,10" fill="#a8d8ea" stroke="#1b1c1e" stroke-width="3.5" stroke-linejoin="round"/>
    <!-- Head -->
    <rect x="44" y="56" width="60" height="86" rx="28" fill="#e6ddd3" stroke="#1b1c1e" stroke-width="3.5"/>
    <circle cx="64" cy="96" r="11" fill="#fff" stroke="#1b1c1e" stroke-width="2.5"/>
    <circle cx="88" cy="96" r="11" fill="#fff" stroke="#1b1c1e" stroke-width="2.5"/>
    <circle cx="64" cy="96" r="2.2" fill="#111"/>
    <circle cx="88" cy="96" r="2.2" fill="#111"/>
    <path d="M62 120 Q76 112 90 122" fill="none" stroke="#1b1c1e" stroke-width="2.5"/>
    <!-- Lab coat -->
    <path d="M40 144 L108 144 L132 340 L98 340 L94 250 L54 250 L48 340 L18 340 Z" fill="#ffffff" stroke="#1b1c1e" stroke-width="3.5"/>
    <path d="M56 144 L92 144 L86 248 L62 248 Z" fill="#82c4cc" stroke="#1b1c1e" stroke-width="2.5"/>
    <!-- Pants & shoes -->
    <path d="M52 300 L96 300 L102 458 L80 458 L74 348 L68 458 L46 458 Z" fill="#705d4e" stroke="#1b1c1e" stroke-width="3.5"/>
    <ellipse cx="52" cy="466" rx="18" ry="8" fill="#2c2e33" stroke="#111" stroke-width="3"/>
    <ellipse cx="96" cy="466" rx="18" ry="8" fill="#2c2e33" stroke="#111" stroke-width="3"/>
  </g>
  <!-- Right round-head boy -->
  <g transform="translate(215, 112)">
    <!-- Backpack -->
    <rect x="92" y="132" width="26" height="84" rx="12" fill="#c94b4b" stroke="#1b1c1e" stroke-width="3.5"/>
    <!-- Brown hair -->
    <circle cx="64" cy="68" r="50" fill="#7c563a" stroke="#1b1c1e" stroke-width="3.5"/>
    <!-- Face -->
    <circle cx="60" cy="76" r="42" fill="#f3cbb0" stroke="#1b1c1e" stroke-width="3.5"/>
    <circle cx="46" cy="74" r="10" fill="#fff" stroke="#1b1c1e" stroke-width="2.5"/>
    <circle cx="72" cy="74" r="10" fill="#fff" stroke="#1b1c1e" stroke-width="2.5"/>
    <circle cx="46" cy="74" r="2.2" fill="#111"/>
    <circle cx="72" cy="74" r="2.2" fill="#111"/>
    <path d="M50 98 Q60 95 68 99" fill="none" stroke="#1b1c1e" stroke-width="2.5"/>
    <!-- Yellow shirt -->
    <path d="M30 120 L92 120 L98 228 L24 228 Z" fill="#f4eb68" stroke="#1b1c1e" stroke-width="3.5"/>
    <!-- Blue jeans -->
    <path d="M28 228 L94 228 L90 368 L66 368 L61 278 L55 368 L32 368 Z" fill="#24529e" stroke="#1b1c1e" stroke-width="3.5"/>
    <ellipse cx="42" cy="374" rx="16" ry="8" fill="#c9ccd1" stroke="#1b1c1e" stroke-width="3"/>
    <ellipse cx="80" cy="374" rx="16" ry="8" fill="#c9ccd1" stroke="#1b1c1e" stroke-width="3"/>
  </g>
</svg>
`);

export const ARTWORK_FOREST_SUIT = svgToDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="560" viewBox="0 0 400 560">
  <defs>
    <linearGradient id="fg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#203125"/>
      <stop offset="100%" stop-color="#111a14"/>
    </linearGradient>
  </defs>
  <rect width="400" height="560" fill="url(#fg)"/>
  <circle cx="200" cy="165" r="72" fill="#e5b997" stroke="#141816" stroke-width="4"/>
  <path d="M132 145 C140 85 260 85 268 145 C242 122 158 122 132 145 Z" fill="#3a2b22" stroke="#141816" stroke-width="4"/>
  <circle cx="176" cy="165" r="5" fill="#181818"/><circle cx="224" cy="165" r="5" fill="#181818"/>
  <path d="M180 198 Q200 212 220 198" fill="none" stroke="#181818" stroke-width="3.5" stroke-linecap="round"/>
  <path d="M98 560 C104 320 142 260 200 260 C258 260 296 320 302 560 Z" fill="#27473a" stroke="#101a15" stroke-width="4"/>
  <polygon points="175,260 225,260 200,380" fill="#eef1ef"/>
  <polygon points="193,268 207,268 209,388 200,404 191,388" fill="#8b3a3a"/>
</svg>
`);

export const ARTWORK_WARM_AVATAR = svgToDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400" viewBox="0 0 400 400">
  <rect width="400" height="400" fill="#f7c8ae"/>
  <circle cx="200" cy="196" r="108" fill="#8c543e" stroke="#1b1412" stroke-width="5"/>
  <path d="M116 205 C124 265 155 292 200 292 C245 292 276 265 284 205 L268 200 C256 232 232 246 200 246 C168 246 144 232 132 200 Z" fill="#1e1513"/>
  <circle cx="164" cy="176" r="8" fill="#1a1210"/><circle cx="236" cy="176" r="8" fill="#1a1210"/>
  <path d="M172 226 Q200 244 228 226" fill="#fff" stroke="#1a1210" stroke-width="4"/>
  <path d="M88 400 C96 325 140 296 200 296 C260 296 304 325 312 400 Z" fill="#d96b52" stroke="#1b1412" stroke-width="5"/>
</svg>
`);

export const ARTWORK_PLAID_CHARACTER = svgToDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="500" viewBox="0 0 400 500">
  <rect width="400" height="500" fill="#f0efec"/>
  <rect x="132" y="180" width="136" height="175" rx="26" fill="#8a3832" stroke="#1b1b1c" stroke-width="4"/>
  <g stroke="#291413" stroke-width="6" opacity="0.5">
    <line x1="168" y1="184" x2="168" y2="352"/><line x1="232" y1="184" x2="232" y2="352"/>
    <line x1="136" y1="230" x2="264" y2="230"/><line x1="136" y1="286" x2="264" y2="286"/>
  </g>
  <rect x="150" y="355" width="44" height="125" rx="10" fill="#2a313c" stroke="#1b1b1c" stroke-width="4"/>
  <rect x="206" y="355" width="44" height="125" rx="10" fill="#2a313c" stroke="#1b1b1c" stroke-width="4"/>
  <circle cx="200" cy="122" r="56" fill="#e5b89a" stroke="#1b1b1c" stroke-width="4"/>
  <path d="M148 110 C156 60 244 60 252 110 C225 94 175 94 148 110 Z" fill="#2d241f" stroke="#1b1b1c" stroke-width="4"/>
  <circle cx="180" cy="124" r="5" fill="#181818"/><circle cx="220" cy="124" r="5" fill="#181818"/>
  <path d="M184 148 Q200 158 216 148" fill="none" stroke="#181818" stroke-width="3.5" stroke-linecap="round"/>
</svg>
`);

export const ARTWORK_CINEMATIC_SCENE = svgToDataUrl(`
<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360">
  <defs>
    <linearGradient id="sky" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0b1526"/>
      <stop offset="50%" stop-color="#1c3554"/>
      <stop offset="100%" stop-color="#2c1d3d"/>
    </linearGradient>
    <radialGradient id="sun" cx="68%" cy="38%" r="35%">
      <stop offset="0%" stop-color="#ffd59e" stop-opacity="0.9"/>
      <stop offset="100%" stop-color="#ff7a59" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="640" height="360" fill="url(#sky)"/>
  <rect width="640" height="360" fill="url(#sun)"/>
  <path d="M0 245 Q160 190 320 232 T640 218 L640 360 L0 360 Z" fill="#101828"/>
  <path d="M0 282 Q190 250 380 284 T640 266 L640 360 L0 360 Z" fill="#070a10"/>
  <circle cx="435" cy="138" r="28" fill="#ffe6c7" opacity="0.92"/>
</svg>
`);

export function generateDynamicArtwork(prompt: string, kind: 'image' | 'video', seed = 1): string {
  const palettes = [
    ['#101b33', '#2d5c9a', '#a8c7fa', '#e5f0ff'],
    ['#1d1226', '#6c2d73', '#e88bd8', '#ffe4fa'],
    ['#0e1f1c', '#1e6e5c', '#74e0c0', '#e3fff6'],
    ['#261710', '#8f4722', '#f2a463', '#fff0e0'],
    ['#14151a', '#3c4043', '#9aa0a6', '#ffffff'],
  ];
  const [c0, c1, c2, c3] = palettes[Math.abs(seed + prompt.length) % palettes.length];
  const safeLabel = (prompt || 'Flow Creation').replace(/[<>&"']/g, '').slice(0, 28);
  return svgToDataUrl(`
  <svg xmlns="http://www.w3.org/2000/svg" width="480" height="600" viewBox="0 0 480 600">
    <defs>
      <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0%" stop-color="${c0}"/>
        <stop offset="60%" stop-color="${c1}"/>
        <stop offset="100%" stop-color="${c0}"/>
      </linearGradient>
      <radialGradient id="orb" cx="50%" cy="42%" r="42%">
        <stop offset="0%" stop-color="${c3}" stop-opacity="0.9"/>
        <stop offset="45%" stop-color="${c2}" stop-opacity="0.45"/>
        <stop offset="100%" stop-color="${c0}" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <rect width="480" height="600" fill="url(#g)"/>
    <circle cx="240" cy="240" r="190" fill="url(#orb)"/>
    <path d="M40 420 Q160 320 260 390 T450 350 L480 600 L0 600 Z" fill="${c0}" opacity="0.72"/>
    <circle cx="${130 + (seed * 37) % 200}" cy="${160 + (seed * 53) % 140}" r="42" fill="${c2}" opacity="0.35"/>
    <rect x="28" y="28" width="${kind === 'video' ? 76 : 56}" height="24" rx="12" fill="rgba(0,0,0,0.45)"/>
    <text x="40" y="44" fill="#fff" font-family="sans-serif" font-size="11" font-weight="600">${kind === 'video' ? 'VEO · CLIP' : 'AI · GEN'}</text>
    <text x="28" y="535" fill="rgba(255,255,255,0.78)" font-family="sans-serif" font-size="14" font-weight="500">${safeLabel}</text>
  </svg>
  `);
}
