<template>
  <!-- 保持原画的画布坐标与各层固有尺寸，整个插画随容器等比缩放。 -->
  <svg class="campus-art" viewBox="0 0 684 396.72" aria-hidden="true" focusable="false">
    <image href="/art/campus/base.svg" x="0" y="0" />
    <image href="/art/campus/sun-and-birds.svg" x="478.21" y="61.57" />
    <image href="/art/campus/distant-pines.svg" x="72.27" y="128.19" />
    <image href="/art/campus/library-masses.svg" x="115.46" y="120.91" />
    <image href="/art/campus/roof-tower.svg" x="258" y="73.88" />
    <image href="/art/campus/left-wing-windows.svg" x="132.95" y="184.15" />
    <image href="/art/campus/right-wing-windows.svg" x="409.98" y="190.99" />
    <image href="/art/campus/central-facade.svg" x="277.53" y="165.28" />
    <image href="/art/campus/masonry-engraving.svg" x="125.65" y="143.65" />
    <image href="/art/campus/library-stairs.svg" x="243.32" y="279.57" />
    <image href="/art/campus/left-pine.svg" x="30.31" y="102.12" />
    <image href="/art/campus/right-pine.svg" x="533.94" y="97.01" />
    <image href="/art/campus/foreground-engraving.svg" x="91.52" y="294.58" />
  </svg>
</template>

<style scoped>
.campus-art { display: block; aspect-ratio: 684 / 396.72; pointer-events: none; }
</style>
