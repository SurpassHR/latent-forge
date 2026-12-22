/** Built-in demo images ported from fast-censoring's Mask Desk. */
export function demoFiles(): File[] {
  const stamp = Date.now();
  const demos = [
    {
      name: '泳池午后.svg',
      svg: `<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="1000" viewBox="0 0 1400 1000">
        <defs>
          <linearGradient id="sky" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#8ad2d7"/><stop offset=".58" stop-color="#c6dfca"/><stop offset="1" stop-color="#f0cc72"/></linearGradient>
          <linearGradient id="pool" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#1e7885"/><stop offset="1" stop-color="#0b3e4d"/></linearGradient>
          <pattern id="grain" width="11" height="11" patternUnits="userSpaceOnUse"><circle cx="2" cy="3" r=".7" fill="#fff" opacity=".16"/><circle cx="8" cy="8" r=".5" fill="#111" opacity=".1"/></pattern>
        </defs>
        <rect width="1400" height="1000" fill="url(#sky)"/>
        <circle cx="1100" cy="210" r="148" fill="#ff6e4e"/>
        <path d="M0 585h1400v415H0z" fill="url(#pool)"/>
        <path d="M0 626h1400M0 724h1400M0 838h1400" stroke="#8be1e1" stroke-width="18" opacity=".55"/>
        <path d="M0 682h1400M0 786h1400" stroke="#07303c" stroke-width="8" opacity=".6"/>
        <circle cx="642" cy="430" r="118" fill="#e4a982"/>
        <path d="M505 635c8-129 58-206 137-206s129 77 137 206z" fill="#f4e2c2"/>
        <path d="M572 383c34-65 110-82 155-29 25 29 31 68 18 103-58-43-120-44-173 12z" fill="#28342d"/>
        <path d="M126 173h328v81H126z" fill="#11120f"/>
        <text x="144" y="231" font-family="Arial, Helvetica, sans-serif" font-size="53" font-weight="800" fill="#f5f6f1" letter-spacing="7">POOL 06</text>
        <text x="1010" y="912" font-family="Arial, Helvetica, sans-serif" font-size="28" font-weight="700" fill="#e9f5ee" letter-spacing="9">WATER / LIGHT / JULY</text>
        <path d="M1172 430c50-82 133-125 201-110-67 24-102 95-123 156z" fill="#1d5a43"/>
        <path d="M1220 385c32-72 94-130 154-139-36 50-61 117-62 183z" fill="#2f7956"/>
        <rect width="1400" height="1000" fill="url(#grain)"/>
      </svg>`,
    },
    {
      name: '夜班列车.svg',
      svg: `<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="1000" viewBox="0 0 1400 1000">
        <defs>
          <linearGradient id="night" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#111d33"/><stop offset=".55" stop-color="#18263d"/><stop offset="1" stop-color="#071019"/></linearGradient>
          <linearGradient id="window" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#f8be69"/><stop offset="1" stop-color="#d65b3e"/></linearGradient>
          <pattern id="scan" width="4" height="4" patternUnits="userSpaceOnUse"><rect width="1" height="4" fill="#fff" opacity=".035"/></pattern>
        </defs>
        <rect width="1400" height="1000" fill="url(#night)"/>
        <rect x="96" y="111" width="1208" height="650" fill="#0d1624" stroke="#60718a" stroke-width="5"/>
        <rect x="141" y="163" width="349" height="374" fill="url(#window)"/>
        <rect x="515" y="163" width="349" height="374" fill="#0a111c" stroke="#42546d" stroke-width="4"/>
        <rect x="889" y="163" width="349" height="374" fill="url(#window)"/>
        <path d="M141 421h349M515 421h349M889 421h349" stroke="#161d29" stroke-width="7"/>
        <circle cx="670" cy="534" r="95" fill="#d7a27d"/>
        <path d="M553 808c20-154 62-228 123-228s110 74 124 228z" fill="#232d3d"/>
        <path d="M590 490c11-68 54-104 107-91 49 12 78 60 72 113-54-27-114-16-179 18z" fill="#0a0c10"/>
        <path d="M158 771h1103" stroke="#f4b657" stroke-width="6" opacity=".8"/>
        <text x="154" y="871" font-family="Arial, Helvetica, sans-serif" font-size="60" font-weight="800" fill="#f4edda" letter-spacing="4">NIGHT LINE / 23:48</text>
        <text x="1010" y="937" font-family="Arial, Helvetica, sans-serif" font-size="24" font-weight="700" fill="#8392a8" letter-spacing="7">NORTHBOUND</text>
        <circle cx="1224" cy="287" r="77" fill="none" stroke="#f4b657" stroke-width="4"/>
        <path d="M1224 232v55l37 23" stroke="#f4b657" stroke-width="5" fill="none"/>
        <rect width="1400" height="1000" fill="url(#scan)"/>
      </svg>`,
    },
    {
      name: '花园来客.svg',
      svg: `<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="1000" viewBox="0 0 1400 1000">
        <defs>
          <linearGradient id="garden" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#efd7cd"/><stop offset=".5" stop-color="#f3bfb4"/><stop offset="1" stop-color="#c9d77b"/></linearGradient>
          <pattern id="dots" width="38" height="38" patternUnits="userSpaceOnUse"><circle cx="5" cy="5" r="3" fill="#313b2b" opacity=".12"/></pattern>
        </defs>
        <rect width="1400" height="1000" fill="url(#garden)"/>
        <rect width="1400" height="1000" fill="url(#dots)"/>
        <circle cx="714" cy="430" r="209" fill="#ffd6b8"/>
        <path d="M526 613c43-254 140-369 220-369s184 115 214 369z" fill="#274535"/>
        <path d="M554 352c30-121 112-198 208-171 84 24 143 110 129 211-88-76-220-87-337-40z" fill="#2c2c22"/>
        <path d="M236 184c95-61 176-48 212 17-82 8-146 44-208 113-26-48-26-91-4-130z" fill="#467e58"/>
        <path d="M1090 698c-74-96-63-190 23-238 28 91 77 151 154 204-53 54-109 69-177 34z" fill="#557f46"/>
        <g fill="#ff6b8b">
          <path d="M182 712c-45-46-34-88 15-88 18 0 30 10 35 28 9-18 23-27 41-25 46 5 50 50 2 87-26 19-58 40-58 40s-17-23-35-42z"/>
          <path d="M1113 226c-39-40-30-77 13-77 16 0 26 9 31 25 8-15 20-23 35-22 41 4 44 44 2 76-23 17-51 35-51 35s-15-20-30-37z"/>
        </g>
        <text x="85" y="92" font-family="Arial, Helvetica, sans-serif" font-size="34" font-weight="800" fill="#263026" letter-spacing="10">GARDEN VISITOR</text>
        <text x="1000" y="925" font-family="Arial, Helvetica, sans-serif" font-size="25" font-weight="700" fill="#263026" letter-spacing="7">SUNDAY / 16:20</text>
      </svg>`,
    },
    {
      name: '红椅与窗.svg',
      svg: `<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="1000" viewBox="0 0 1400 1000">
        <defs>
          <linearGradient id="wall" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#dad6c5"/><stop offset="1" stop-color="#b8b49f"/></linearGradient>
          <linearGradient id="day" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#a8d4df"/><stop offset="1" stop-color="#e9d28d"/></linearGradient>
        </defs>
        <rect width="1400" height="1000" fill="url(#wall)"/>
        <rect x="775" y="112" width="441" height="586" fill="url(#day)" stroke="#4d4d42" stroke-width="15"/>
        <path d="M995 112v586M775 405h441" stroke="#4d4d42" stroke-width="12"/>
        <rect x="179" y="565" width="440" height="281" fill="#c33226"/>
        <rect x="229" y="479" width="342" height="128" fill="#d84533" transform="skewX(-5)"/>
        <path d="M203 846h69v89h-69zM530 846h69v89h-69z" fill="#24241d"/>
        <circle cx="382" cy="407" r="82" fill="#e8b18d"/>
        <path d="M317 459c21-68 65-103 123-95 51 7 86 48 89 101z" fill="#343228"/>
        <text x="96" y="132" font-family="Arial, Helvetica, sans-serif" font-size="54" font-weight="800" fill="#22231d" letter-spacing="3">ROOM 41</text>
        <text x="97" y="180" font-family="Arial, Helvetica, sans-serif" font-size="20" font-weight="700" fill="#4c4c42" letter-spacing="8">A QUIET AFTERNOON</text>
        <path d="M124 910h1152" stroke="#4a4b41" stroke-width="5"/>
      </svg>`,
    },
  ];
  return demos.map(
    (demo, index) =>
      new File([demo.svg], demo.name, {
        type: 'image/svg+xml',
        lastModified: stamp + index,
      })
  );
}
