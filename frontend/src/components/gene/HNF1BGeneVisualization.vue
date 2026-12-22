<!-- HNF1B Gene Structure Visualization -->
<template>
  <v-card class="gene-viz-card">
    <v-card-title class="text-h6 bg-grey-lighten-4">
      <v-icon left :color="effectiveViewMode === 'cnv' ? 'error' : 'primary'">
        {{ effectiveViewMode === 'cnv' ? 'mdi-chart-box-outline' : 'mdi-dna' }}
      </v-icon>
      {{
        effectiveViewMode === 'cnv'
          ? '17q12 Region - Copy Number Variants'
          : 'HNF1B Gene - SNVs and Small Variants'
      }}
      <v-tooltip
        location="bottom"
        :aria-label="
          effectiveViewMode === 'cnv'
            ? 'View 17q12 region in UCSC Genome Browser'
            : 'View HNF1B in UCSC Genome Browser'
        "
      >
        <template #activator="{ props }">
          <v-btn
            icon
            size="x-small"
            variant="text"
            v-bind="props"
            :href="
              effectiveViewMode === 'cnv'
                ? 'https://genome.ucsc.edu/cgi-bin/hgTracks?db=hg38&position=chr17%3A36458167-37854616'
                : 'https://genome.ucsc.edu/cgi-bin/hgTracks?db=hg38&position=chr17%3A37686430-37745059'
            "
            target="_blank"
            rel="noopener noreferrer"
            class="ml-1"
            :aria-label="
              effectiveViewMode === 'cnv'
                ? 'View 17q12 region in UCSC Genome Browser (GRCh38)'
                : 'View HNF1B in UCSC Genome Browser (GRCh38)'
            "
          >
            <v-icon size="small"> mdi-open-in-new </v-icon>
          </v-btn>
        </template>
        <span>{{
          effectiveViewMode === 'cnv'
            ? 'View 17q12 region in UCSC (GRCh38)'
            : 'View HNF1B in UCSC (GRCh38)'
        }}</span>
      </v-tooltip>
      <v-spacer />
      <v-chip size="small" color="info">
        {{ variantsWithPositions.length }} variant{{
          variantsWithPositions.length !== 1 ? 's' : ''
        }}
      </v-chip>
    </v-card-title>

    <v-card-text>
      <!-- View Mode Toggle -->
      <v-row v-if="hasExtendedCNV" class="mb-3">
        <v-col cols="12">
          <v-alert
            type="warning"
            variant="tonal"
            density="compact"
            rounded="lg"
            :text="`${extendedVariantLabel} extends beyond the HNF1B gene (${formatCNVSize()}).`"
          />
          <!-- Toggle button: only show when not in forced mode (i.e., when used standalone) -->
          <v-btn-group v-if="showViewModeToggle" mandatory class="mt-2">
            <v-btn
              :variant="effectiveViewMode === 'gene' ? 'flat' : 'outlined'"
              color="primary"
              @click="viewMode = 'gene'"
            >
              <v-icon left> mdi-dna </v-icon>
              HNF1B Detail
            </v-btn>
            <v-btn
              :variant="effectiveViewMode === 'cnv' ? 'flat' : 'outlined'"
              color="warning"
              @click="viewMode = 'cnv'"
            >
              <v-icon left> mdi-chart-box-outline </v-icon>
              17q12 Region ({{ formatRegionSize() }})
            </v-btn>
          </v-btn-group>
        </v-col>
      </v-row>

      <!-- Variant filter + colour-by controls (all-variants view only) -->
      <v-row v-if="!currentVariantId" class="mb-1 pt-4">
        <v-col cols="12">
          <VariantPlotControls v-model="filterState" :variants="variantsWithPositions" />
          <div
            v-if="displayVariants.length !== variantsWithPositions.length"
            class="filter-indicator mt-1"
          >
            <v-icon size="small" color="primary" class="mr-1"> mdi-filter </v-icon>
            <span class="text-body-2">
              Showing {{ displayVariants.length }} of {{ variantsWithPositions.length }} variants
            </span>
          </div>
        </v-col>
      </v-row>

      <!-- Legend (glyph shapes) -->
      <v-row class="mb-2">
        <v-col cols="12">
          <div class="legend-container">
            <v-chip size="small" color="blue">
              <v-icon left size="small"> mdi-square </v-icon>
              Exon (click to zoom)
            </v-chip>
            <v-chip size="small" color="grey">
              <v-icon left size="small"> mdi-minus </v-icon>
              Intron
            </v-chip>
            <v-chip size="small" variant="tonal">
              <v-icon left size="small"> mdi-circle </v-icon>
              SNV
            </v-chip>
            <v-chip v-if="indelVariants.length > 0" size="small" color="deep-orange">
              <v-icon left size="small"> mdi-rectangle-outline </v-icon>
              Small Variant (&lt;50bp)
            </v-chip>
            <v-chip v-if="spliceVariants.length > 0" size="small" color="primary">
              <v-icon left size="small"> mdi-rhombus </v-icon>
              Splice Variant
            </v-chip>
            <!-- "Current" chip: only show when there are multiple variants to distinguish from -->
            <v-chip
              v-if="currentVariantId && variantsWithPositions.length > 1"
              size="small"
              color="purple"
            >
              <v-icon left size="small"> mdi-star </v-icon>
              Current
            </v-chip>
          </div>
        </v-col>
      </v-row>

      <!-- SVG Visualization -->
      <div ref="svgContainer" class="svg-container">
        <svg
          ref="geneSvg"
          :width="svgWidth"
          :height="dynamicSvgHeight"
          class="gene-visualization"
          tabindex="0"
          role="group"
          :aria-label="`${effectiveViewMode === 'cnv' ? '17q12 region' : 'HNF1B gene'} plot. Press plus or minus to zoom and 0 to reset.`"
          @keydown="handleKeyboardShortcuts"
          @mouseleave="hideTooltip"
        >
          <!-- Chromosome label -->
          <text :x="margin.left" :y="20" class="chromosome-label">
            {{
              effectiveViewMode === 'cnv'
                ? `Chromosome ${chr17q12Region.cytoBand} • ${chr17q12Region.name}`
                : 'Chromosome 17q12 • HNF1B (TCF2) • chr17:37,686,430-37,745,059 (58.6 kb)'
            }}
          </text>

          <!-- Gene coordinates (showing visible range) -->
          <text :x="margin.left" :y="dynamicSvgHeight - 10" class="coordinate-label">
            {{ formatCoordinate(visibleGeneStart) }}
          </text>
          <text
            :x="svgWidth - margin.right"
            :y="dynamicSvgHeight - 10"
            text-anchor="end"
            class="coordinate-label"
          >
            {{ formatCoordinate(visibleGeneEnd) }}
          </text>
          <!-- Zoom indicator -->
          <text
            v-if="zoomedExon"
            :x="svgWidth / 2"
            :y="dynamicSvgHeight - 10"
            text-anchor="middle"
            class="zoom-indicator-label"
            fill="#FF6F00"
          >
            Zoomed to Exon {{ zoomedExon.number }} ({{ zoomedExon.size }} bp) - Click exon again or
            Reset to zoom out
          </text>

          <!-- Zoom Group: All visualization content that should zoom/pan -->
          <g id="zoom-group">
            <!-- Intron line (backbone) -->
            <line
              :x1="margin.left"
              :y1="hnf1bTrackY"
              :x2="svgWidth - margin.right"
              :y2="hnf1bTrackY"
              stroke="#9E9E9E"
              stroke-width="3"
            />

            <!-- Exons -->
            <g v-for="exon in exons" :key="`exon-${exon.number}`">
              <rect
                :x="scalePosition(exon.start)"
                :y="hnf1bTrackY - exonHeight / 2"
                :width="Math.max(scalePosition(exon.end) - scalePosition(exon.start), 2)"
                :height="exonHeight"
                :fill="getExonColor(exon)"
                :stroke="zoomedExon?.number === exon.number ? '#FF6F00' : '#1565C0'"
                :stroke-width="zoomedExon?.number === exon.number ? 4 : 2"
                class="exon-rect"
                :class="{ 'exon-zoomed': zoomedExon?.number === exon.number }"
                @mouseenter="showExonTooltip($event, exon)"
                @mousemove="updateTooltipPosition($event)"
                @click="handleExonClick(exon)"
              />
              <!-- Exon label: hidden in region view to avoid clutter -->
              <text
                v-if="effectiveViewMode !== 'cnv'"
                :x="
                  scalePosition(exon.start) +
                  (scalePosition(exon.end) - scalePosition(exon.start)) / 2
                "
                :y="hnf1bTrackY - exonHeight / 2 - 8"
                text-anchor="middle"
                class="exon-label"
              >
                E{{ exon.number }}
              </text>
            </g>

            <!-- Gene Track (CNV mode only) -->
            <g v-if="effectiveViewMode === 'cnv'">
              <!-- Gene track title -->
              <text :x="margin.left" :y="centerY - 120" class="gene-track-label" font-weight="600">
                Genes in 17q12 Region:
              </text>

              <!-- Gene rectangles -->
              <g v-for="(gene, index) in chr17q12Genes" :key="`gene-${gene.symbol}`">
                <rect
                  :x="scalePosition(gene.start)"
                  :y="centerY - 60"
                  :width="Math.max(scalePosition(gene.end) - scalePosition(gene.start), 2)"
                  :height="20"
                  :fill="gene.color"
                  :stroke="
                    gene.clinicalSignificance === 'critical'
                      ? 'rgb(var(--v-theme-error))'
                      : 'rgb(var(--v-theme-on-surface))'
                  "
                  :stroke-width="gene.clinicalSignificance === 'critical' ? 3 : 1"
                  :opacity="0.8"
                  class="gene-rect"
                  @mouseenter="showGeneTooltip($event, gene)"
                  @mousemove="updateTooltipPosition($event)"
                />
                <!-- Gene label with connecting line - show ALL genes in 6 staggered rows (3 above, 3 below) -->
                <!-- Use collision-aware distribution to minimize overlap -->
                <g>
                  <!-- Connecting line from gene to label -->
                  <line
                    :x1="
                      scalePosition(gene.start) +
                      (scalePosition(gene.end) - scalePosition(gene.start)) / 2
                    "
                    :y1="getGeneLabelRow(index, gene) < 3 ? centerY - 60 : centerY - 40"
                    :x2="
                      scalePosition(gene.start) +
                      (scalePosition(gene.end) - scalePosition(gene.start)) / 2
                    "
                    :y2="getGeneLabelLineEndY(getGeneLabelRow(index, gene))"
                    stroke="rgb(var(--v-theme-on-surface))"
                    stroke-width="1"
                    stroke-dasharray="2,2"
                    opacity="0.7"
                  />
                  <!-- Gene label -->
                  <text
                    :x="
                      scalePosition(gene.start) +
                      (scalePosition(gene.end) - scalePosition(gene.start)) / 2
                    "
                    :y="getGeneLabelYPosition(getGeneLabelRow(index, gene))"
                    text-anchor="middle"
                    class="gene-name-label"
                    font-size="10"
                    font-weight="600"
                    :fill="
                      gene.clinicalSignificance === 'critical' ||
                      gene.clinicalSignificance === 'high'
                        ? 'rgb(var(--v-theme-error))'
                        : 'rgb(var(--v-theme-on-surface))'
                    "
                    pointer-events="none"
                  >
                    {{ gene.symbol }}
                  </text>
                </g>
              </g>
            </g>

            <!-- Deletions and duplications drawn as background bars -->
            <g v-for="(cnv, index) in rangeVariants" :key="`cnv-${index}`">
              <!-- CNV deletion/duplication bar -->
              <rect
                v-if="cnv.start && cnv.end && getCNVDisplayCoords(cnv).width > 0"
                :x="getCNVDisplayCoords(cnv).x"
                :y="cnvBarY(index)"
                :width="getCNVDisplayCoords(cnv).width"
                :height="cnvBarHeight"
                :fill="getCNVColor(cnv)"
                :opacity="0.7"
                stroke="rgb(var(--v-theme-on-surface))"
                stroke-width="1"
                class="cnv-rect"
                @mouseenter="showVariantTooltip($event, cnv)"
                @mousemove="updateTooltipPosition($event)"
                @click="handleVariantClick(cnv)"
              />
            </g>

            <!-- Indel markers (small deletions/insertions < 50bp) -->
            <!-- Only shown in gene mode, not CNV mode -->
            <template v-if="effectiveViewMode !== 'cnv'">
              <g v-for="(indel, index) in indelVariants" :key="`indel-${index}`">
                <!-- Indel deletion bar (positioned below HNF1B track with larger gap) -->
                <rect
                  v-if="indel.start && indel.end"
                  :x="scalePosition(indel.start)"
                  :y="hnf1bTrackY + exonHeight / 2 + 30"
                  :width="Math.max(scalePosition(indel.end) - scalePosition(indel.start), 3)"
                  :height="25"
                  :fill="getVariantColor(indel)"
                  stroke="rgb(var(--v-theme-on-surface))"
                  :stroke-width="1"
                  :opacity="0.9"
                  class="indel-rect"
                  @mouseenter="showVariantTooltip($event, indel)"
                  @mousemove="updateTooltipPosition($event)"
                  @click="handleVariantClick(indel)"
                />
                <!-- Connecting line from indel to affected exon region -->
                <line
                  v-if="indel.start && indel.end"
                  :x1="scalePosition(indel.start)"
                  :y1="hnf1bTrackY + exonHeight / 2"
                  :x2="scalePosition(indel.start)"
                  :y2="hnf1bTrackY + exonHeight / 2 + 30"
                  stroke="rgb(var(--v-theme-on-surface))"
                  stroke-width="1"
                  opacity="0.6"
                />
                <line
                  v-if="indel.start && indel.end"
                  :x1="scalePosition(indel.end)"
                  :y1="hnf1bTrackY + exonHeight / 2"
                  :x2="scalePosition(indel.end)"
                  :y2="hnf1bTrackY + exonHeight / 2 + 30"
                  stroke="rgb(var(--v-theme-on-surface))"
                  stroke-width="1"
                  opacity="0.6"
                />
                <!-- Indel label for current variant (positioned below the bar) -->
                <text
                  v-if="indel.isCurrentVariant"
                  :x="
                    scalePosition(indel.start) +
                    (scalePosition(indel.end) - scalePosition(indel.start)) / 2
                  "
                  :y="hnf1bTrackY + exonHeight / 2 + 65"
                  text-anchor="middle"
                  class="indel-label-text"
                  fill="#9C27B0"
                  font-size="13"
                  font-weight="bold"
                  pointer-events="none"
                >
                  {{ indel.simple_id || indel.variant_id }}
                </text>
                <!-- Star icon for current indel (next to label) -->
                <text
                  v-if="indel.isCurrentVariant"
                  :x="
                    scalePosition(indel.start) +
                    (scalePosition(indel.end) - scalePosition(indel.start)) / 2 -
                    35
                  "
                  :y="hnf1bTrackY + exonHeight / 2 + 65"
                  text-anchor="middle"
                  class="indel-label-text"
                  fill="#9C27B0"
                  font-size="13"
                  font-weight="bold"
                  pointer-events="none"
                >
                  ★
                </text>
              </g>
            </template>

            <!-- SNV markers -->
            <!-- Only shown in gene mode, not CNV mode -->
            <template v-if="effectiveViewMode !== 'cnv'">
              <g v-for="(variant, index) in snvVariants" :key="`snv-${index}`">
                <!-- Connecting line (longer to avoid exon label overlap) -->
                <line
                  v-if="variant.position"
                  :x1="scalePosition(variant.position)"
                  :y1="hnf1bTrackY - exonHeight / 2"
                  :x2="scalePosition(variant.position)"
                  :y2="hnf1bTrackY - exonHeight / 2 - 50 - (index % 3) * 12"
                  :stroke="variant.isCurrentVariant ? '#9C27B0' : '#BDBDBD'"
                  :stroke-width="variant.isCurrentVariant ? 2 : 1"
                  stroke-dasharray="2,2"
                />
                <!-- Variant marker circle (removed purple border for non-current) -->
                <circle
                  v-if="variant.position"
                  :cx="scalePosition(variant.position)"
                  :cy="hnf1bTrackY - exonHeight / 2 - 50 - (index % 3) * 12"
                  :r="variant.isCurrentVariant ? 15 : 5"
                  :fill="getVariantColor(variant)"
                  :stroke="variant.isCurrentVariant ? '#9C27B0' : 'none'"
                  :stroke-width="variant.isCurrentVariant ? 5 : 0"
                  :opacity="variant.isCurrentVariant ? 1 : 0.7"
                  class="variant-circle"
                  :class="{ 'current-variant': variant.isCurrentVariant }"
                  @mouseenter="showVariantTooltip($event, variant)"
                  @mousemove="updateTooltipPosition($event)"
                  @click="handleVariantClick(variant)"
                />
                <!-- Star icon for current variant -->
                <text
                  v-if="variant.position && variant.isCurrentVariant"
                  :x="scalePosition(variant.position)"
                  :y="hnf1bTrackY - exonHeight / 2 - 50 - (index % 3) * 12 + 6"
                  text-anchor="middle"
                  class="variant-star-icon"
                  fill="white"
                  font-size="16"
                  font-weight="bold"
                  pointer-events="none"
                >
                  ★
                </text>
                <!-- Variant label for current variant -->
                <text
                  v-if="variant.position && variant.isCurrentVariant"
                  :x="scalePosition(variant.position)"
                  :y="hnf1bTrackY - exonHeight / 2 - 90"
                  text-anchor="middle"
                  class="variant-label-text"
                  fill="#9C27B0"
                  font-size="14"
                  font-weight="bold"
                  pointer-events="none"
                >
                  {{ variant.simple_id || variant.variant_id }}
                </text>
                <!-- Protein notation for current variant -->
                <text
                  v-if="variant.position && variant.isCurrentVariant && variant.protein"
                  :x="scalePosition(variant.position)"
                  :y="hnf1bTrackY - exonHeight / 2 - 75"
                  text-anchor="middle"
                  class="variant-protein-text"
                  fill="rgb(var(--v-theme-on-surface))"
                  font-size="11"
                  pointer-events="none"
                >
                  {{ extractPNotation(variant.protein) }}
                </text>
              </g>
            </template>

            <!-- Splice variant markers (diamonds) -->
            <!-- Only shown in gene mode, not CNV mode -->
            <template v-if="effectiveViewMode !== 'cnv'">
              <g v-for="(variant, index) in spliceVariants" :key="`splice-${index}`">
                <!-- Connecting line (same as SNVs but with different end position) -->
                <line
                  v-if="variant.position"
                  :x1="scalePosition(variant.position)"
                  :y1="hnf1bTrackY - exonHeight / 2"
                  :x2="scalePosition(variant.position)"
                  :y2="hnf1bTrackY - exonHeight / 2 - 50 - (index % 3) * 12"
                  :stroke="variant.isCurrentVariant ? '#9C27B0' : '#BDBDBD'"
                  :stroke-width="variant.isCurrentVariant ? 2 : 1"
                  stroke-dasharray="2,2"
                />
                <!-- Diamond marker (rotated square) -->
                <rect
                  v-if="variant.position"
                  :x="scalePosition(variant.position) - (variant.isCurrentVariant ? 10.5 : 3.5)"
                  :y="
                    hnf1bTrackY -
                    exonHeight / 2 -
                    50 -
                    (index % 3) * 12 -
                    (variant.isCurrentVariant ? 10.5 : 3.5)
                  "
                  :width="variant.isCurrentVariant ? 21 : 7"
                  :height="variant.isCurrentVariant ? 21 : 7"
                  :fill="getVariantColor(variant)"
                  :stroke="variant.isCurrentVariant ? '#9C27B0' : 'none'"
                  :stroke-width="variant.isCurrentVariant ? 3 : 0"
                  :opacity="variant.isCurrentVariant ? 1 : 0.7"
                  :transform="`rotate(45, ${scalePosition(variant.position)}, ${hnf1bTrackY - exonHeight / 2 - 50 - (index % 3) * 12})`"
                  class="variant-diamond"
                  :class="{ 'current-variant': variant.isCurrentVariant }"
                  @mouseenter="showVariantTooltip($event, variant)"
                  @mousemove="updateTooltipPosition($event)"
                  @click="handleVariantClick(variant)"
                />
                <!-- Star icon for current splice variant -->
                <text
                  v-if="variant.position && variant.isCurrentVariant"
                  :x="scalePosition(variant.position)"
                  :y="hnf1bTrackY - exonHeight / 2 - 50 - (index % 3) * 12 + 5"
                  text-anchor="middle"
                  class="variant-star-icon"
                  fill="white"
                  font-size="14"
                  font-weight="bold"
                  pointer-events="none"
                >
                  ★
                </text>
                <!-- Variant label for current splice variant -->
                <text
                  v-if="variant.position && variant.isCurrentVariant"
                  :x="scalePosition(variant.position)"
                  :y="hnf1bTrackY - exonHeight / 2 - 90"
                  text-anchor="middle"
                  class="variant-label-text"
                  fill="#9C27B0"
                  font-size="14"
                  font-weight="bold"
                  pointer-events="none"
                >
                  {{ variant.simple_id || variant.variant_id }}
                </text>
                <!-- Transcript notation for current splice variant -->
                <text
                  v-if="variant.position && variant.isCurrentVariant && variant.transcript"
                  :x="scalePosition(variant.position)"
                  :y="hnf1bTrackY - exonHeight / 2 - 75"
                  text-anchor="middle"
                  class="variant-protein-text"
                  fill="rgb(var(--v-theme-on-surface))"
                  font-size="11"
                  pointer-events="none"
                >
                  {{ extractCNotation(variant.transcript) }}
                </text>
              </g>
            </template>
          </g>
        </svg>
      </div>

      <!-- Zoom Controls -->
      <v-row class="mt-3">
        <v-col cols="12" class="text-center">
          <v-btn-group density="compact">
            <v-btn size="small" aria-label="Zoom in" data-testid="zoom-in" @click="zoomIn">
              <v-icon>mdi-magnify-plus</v-icon>
            </v-btn>
            <v-btn size="small" aria-label="Zoom out" data-testid="zoom-out" @click="zoomOut">
              <v-icon>mdi-magnify-minus</v-icon>
            </v-btn>
            <v-btn size="small" aria-label="Reset zoom" data-testid="zoom-reset" @click="resetZoom">
              <v-icon>mdi-magnify</v-icon>
              Reset
            </v-btn>
          </v-btn-group>
        </v-col>
      </v-row>
    </v-card-text>

    <!-- Floating Tooltip -->
    <div
      v-if="tooltipVisible && tooltipContent"
      :style="{
        position: 'fixed',
        left: tooltipX + 'px',
        top: tooltipY + 'px',
        zIndex: 9999,
      }"
      class="custom-tooltip"
    >
      <v-card max-width="350" elevation="8">
        <v-card-text class="pa-3">
          <div v-if="tooltipContent.type === 'exon'">
            <div class="text-h6 mb-2">Exon {{ tooltipContent.data.number }}</div>
            <div class="text-body-2">
              <strong>Position:</strong> chr17:{{ formatCoordinate(tooltipContent.data.start) }}-{{
                formatCoordinate(tooltipContent.data.end)
              }}
            </div>
            <div class="text-body-2"><strong>Size:</strong> {{ tooltipContent.data.size }} bp</div>
            <div v-if="tooltipContent.data.domain" class="text-body-2">
              <strong>Domain:</strong> {{ tooltipContent.data.domain }}
            </div>
            <div class="text-caption mt-2 text-grey">
              <v-icon size="small" left> mdi-magnify-plus-outline </v-icon>
              Click to zoom to this exon
            </div>
          </div>
          <div v-else-if="tooltipContent.type === 'variant'">
            <div class="text-h6 mb-2">
              {{ tooltipContent.data.simple_id || tooltipContent.data.variant_id }}
            </div>
            <div v-if="tooltipContent.data.indelType" class="text-body-2 mb-1">
              <strong>Type:</strong> {{ tooltipContent.data.indelType }}
            </div>
            <div v-if="tooltipContent.data.transcript" class="text-body-2">
              {{ extractCNotation(tooltipContent.data.transcript) }}
            </div>
            <div v-if="tooltipContent.data.protein" class="text-body-2">
              {{ extractPNotation(tooltipContent.data.protein) }}
            </div>
            <div class="mt-2">
              <v-chip :color="getVariantColor(tooltipContent.data)" size="small">
                {{ tooltipContent.data.classificationVerdict || 'Unknown' }}
              </v-chip>
            </div>
            <div class="text-caption mt-2 text-grey">Click to view details</div>
          </div>
          <div v-else-if="tooltipContent.type === 'gene'">
            <div class="text-h6 mb-2">
              {{ tooltipContent.data.symbol }}
            </div>
            <div class="text-body-2 mb-1">
              <strong>{{ tooltipContent.data.name }}</strong>
            </div>
            <div class="text-body-2">
              chr17:{{ formatCoordinate(tooltipContent.data.start) }}-{{
                formatCoordinate(tooltipContent.data.end)
              }}
            </div>
            <div class="text-body-2">
              Size: {{ (tooltipContent.data.size / 1000).toFixed(1) }} kb
            </div>
            <div v-if="tooltipContent.data.function" class="text-body-2 mt-2">
              <strong>Function:</strong> {{ tooltipContent.data.function }}
            </div>
            <div v-if="tooltipContent.data.phenotype" class="text-body-2 mt-1">
              <strong>Phenotype:</strong> {{ tooltipContent.data.phenotype }}
            </div>
            <v-chip
              v-if="tooltipContent.data.clinicalSignificance !== 'unknown'"
              :color="tooltipContent.data.color"
              size="small"
              class="mt-2"
            >
              {{ tooltipContent.data.clinicalSignificance }} significance
            </v-chip>
          </div>
        </v-card-text>
      </v-card>
    </div>
  </v-card>
</template>

<script>
import * as d3 from 'd3';
import { extractCNotation, extractPNotation } from '@/utils/hgvs';
import { CNV_MIN_LENGTH_BP, getCNVDetails, isRangeVariant } from '@/utils/variants';
import { getReferenceGenomicRegion } from '@/api';
import {
  HNF1B_EXONS,
  CHR17Q12_REGION_DEFAULT,
  HNF1B_GENE_BOUNDARIES,
  getExonColor as getExonColorUtil,
  getCNVColor as getCNVColorUtil,
  formatCoordinate as formatCoordinateUtil,
  formatSize,
  isVariantIndel,
  isVariantSpliceVariant,
  getIndelDetails as getIndelDetailsUtil,
} from '@/utils/geneVisualization';
import { isPlainKey, isWheelZoom } from '@/utils/plotInteraction';
import { calculateTooltipPosition } from '@/utils/tooltip';
import {
  createDefaultFilterState,
  getVariantColorByMode,
  isVariantVisibleByFilters,
} from '@/utils/variantFilters';
import VariantPlotControls from '@/components/gene/VariantPlotControls.vue';

export default {
  name: 'HNF1BGeneVisualization',
  components: { VariantPlotControls },
  props: {
    variants: {
      type: Array,
      default: () => [],
    },
    currentVariantId: {
      type: String,
      default: null,
    },
    forceViewMode: {
      type: String,
      default: null,
      validator: (value) => value === null || ['gene', 'cnv'].includes(value),
    },
  },
  emits: ['variant-clicked'],
  data() {
    return {
      svgWidth: 1000,
      svgHeight: 480,
      margin: { top: 130, right: 50, bottom: 130, left: 50 },
      exonHeight: 40,
      cnvBarHeight: 15,
      geneStart: HNF1B_GENE_BOUNDARIES.start,
      geneEnd: HNF1B_GENE_BOUNDARIES.end,
      tooltipVisible: false,
      tooltipX: 0,
      tooltipY: 0,
      tooltipContent: null,
      zoomLevel: 1,
      zoomedExon: null,
      viewMode: 'gene',
      // Filter state: pathogenicity + consequence multi-select + colour-by mode
      filterState: createDefaultFilterState(),
      loading: false,
      apiError: null,
      chr17q12Region: { ...CHR17Q12_REGION_DEFAULT },
      chr17q12Genes: [],
      d3Zoom: null,
      d3Transform: null,
      exons: [...HNF1B_EXONS],
    };
  },
  computed: {
    // Effective view mode: use forceViewMode if provided, otherwise use local viewMode
    effectiveViewMode() {
      return this.forceViewMode || this.viewMode;
    },
    // Show toggle button only when not forced to a specific mode
    showViewModeToggle() {
      return this.forceViewMode === null;
    },
    // Tall enough for the last CNV bar plus the coordinate labels below it.
    // Tracks sit at a fixed offset from the top, so extra height only adds
    // room at the bottom.
    dynamicSvgHeight() {
      const count = this.rangeVariants.length;
      if (count === 0) return this.svgHeight;
      const coordinateLabelSpace = 35;
      const lastBarBottom = this.cnvBarY(count - 1) + this.cnvBarHeight;
      return Math.max(this.svgHeight, lastBarBottom + coordinateLabelSpace);
    },
    centerY() {
      // Region view: room for the chromosome label, track title and three
      // rows of gene labels above the gene track.
      return this.effectiveViewMode === 'cnv' ? 180 : this.svgHeight / 2;
    },
    plotSize() {
      return [this.svgWidth, this.dynamicSvgHeight];
    },
    // HNF1B track Y position (shifted down in CNV mode to avoid overlap with gene labels)
    hnf1bTrackY() {
      // In CNV mode, shift down by 60px to leave space for gene labels below the 17q12 genes
      return this.effectiveViewMode === 'cnv' ? this.centerY + 60 : this.centerY;
    },
    visibleGeneStart() {
      if (this.zoomedExon) {
        // Add padding around exon (200bp on each side)
        return Math.max(this.zoomedExon.start - 200, this.geneStart);
      }
      // CNV mode: show full 17q12 region
      if (this.effectiveViewMode === 'cnv') {
        return this.chr17q12Region.start;
      }
      return this.geneStart;
    },
    visibleGeneEnd() {
      if (this.zoomedExon) {
        // Add padding around exon (200bp on each side)
        return Math.min(this.zoomedExon.end + 200, this.geneEnd);
      }
      // CNV mode: show full 17q12 region
      if (this.effectiveViewMode === 'cnv') {
        return this.chr17q12Region.end;
      }
      return this.geneEnd;
    },
    currentVariantCNVDetails() {
      // Parse CNV details directly from currentVariantId if it's a CNV
      // Format: var:HNF1B:17:36459258-37832869:DEL
      if (!this.currentVariantId) return null;

      const cnvMatch = this.currentVariantId.match(/(\d+|X|Y|MT?):(\d+)-(\d+):([A-Z]+)/);
      if (cnvMatch) {
        return {
          chromosome: cnvMatch[1],
          start: parseInt(cnvMatch[2]),
          end: parseInt(cnvMatch[3]),
          type: cnvMatch[4],
        };
      }
      return null;
    },
    hasExtendedCNV() {
      // Check if there are CNVs in the variants array that extend beyond HNF1B
      const hasCNVsInArray = this.rangeVariants.some(
        (cnv) => cnv.start < this.geneStart - 10000 || cnv.end > this.geneEnd + 10000
      );

      // Also check if current variant ID itself is an extended CNV
      if (this.currentVariantCNVDetails) {
        const { start, end } = this.currentVariantCNVDetails;
        return hasCNVsInArray || start < this.geneStart - 10000 || end > this.geneEnd + 10000;
      }

      return hasCNVsInArray;
    },
    extendedVariantLabel() {
      // The largest range comes first; shorter ones are not copy number variants.
      const size = this.rangeVariants[0]?.size ?? 0;
      return size >= CNV_MIN_LENGTH_BP ? 'CNV' : 'Structural variant';
    },
    variantsWithPositions() {
      // If currentVariantId is provided, show only that variant (used on variant detail page)
      // If no currentVariantId, show all variants (used on homepage)
      const filteredVariants = this.currentVariantId
        ? this.variants.filter((v) => v.variant_id === this.currentVariantId)
        : this.variants;

      return filteredVariants
        .map((v) => ({
          ...v,
          isCurrentVariant: v.variant_id === this.currentVariantId,
          position: this.extractVariantPosition(v),
          isRange: isRangeVariant(v),
          isIndel: this.isIndel(v),
          isSpliceVariant: this.isSpliceVariant(v),
        }))
        .filter((v) => v.position !== null);
    },
    // Position-valid variants after applying the pathogenicity + consequence
    // filters. On a single-variant detail view (currentVariantId) the filters
    // are bypassed so the focused variant is never hidden.
    displayVariants() {
      if (this.currentVariantId) {
        return this.variantsWithPositions;
      }
      return this.variantsWithPositions.filter((v) =>
        isVariantVisibleByFilters(v, this.filterState)
      );
    },
    snvVariants() {
      return this.displayVariants.filter((v) => !v.isRange && !v.isIndel && !v.isSpliceVariant);
    },
    spliceVariants() {
      return this.displayVariants.filter((v) => v.isSpliceVariant);
    },
    indelVariants() {
      return this.displayVariants
        .filter((v) => v.isIndel)
        .map((v) => {
          const details = this.getIndelDetails(v);
          return {
            ...v,
            start: details?.start ? parseInt(details.start) : null,
            end: details?.end ? parseInt(details.end) : null,
            indelType: details?.type,
          };
        })
        .filter((v) => v.start && v.end);
    },
    rangeVariants() {
      const rangesFromArray = this.displayVariants
        .filter((v) => v.isRange)
        .map((v) => {
          const cnvDetails = this.getCNVDetails(v);
          return {
            ...v,
            start: cnvDetails?.start ? parseInt(cnvDetails.start) : null,
            end: cnvDetails?.end ? parseInt(cnvDetails.end) : null,
            cnvType: cnvDetails?.type,
            size: cnvDetails ? parseInt(cnvDetails.end) - parseInt(cnvDetails.start) + 1 : 0,
          };
        })
        .filter((v) => v.start && v.end)
        .sort((a, b) => b.size - a.size); // Sort by size descending (largest first)

      // If variants array is empty but current variant is a range, add it
      if (rangesFromArray.length === 0 && this.currentVariantCNVDetails) {
        return [
          {
            variant_id: this.currentVariantId,
            isCurrentVariant: true,
            start: this.currentVariantCNVDetails.start,
            end: this.currentVariantCNVDetails.end,
            cnvType: this.currentVariantCNVDetails.type,
            classificationVerdict: 'PATHOGENIC', // Default for current variant
            size: this.currentVariantCNVDetails.end - this.currentVariantCNVDetails.start + 1,
          },
        ];
      }

      return rangesFromArray;
    },
    geneLabelRowAssignments() {
      // Collision-aware row assignment for gene labels
      // Returns a map of gene symbol -> row number (0-5)
      // Rows 0-2: Above gene track (top to bottom)
      // Rows 3-5: Below gene track (top to bottom)

      if (this.effectiveViewMode !== 'cnv') return {};

      const genes = this.chr17q12Genes;
      const assignments = {};

      // Track occupied regions for each row (array of {start, end} ranges in pixels)
      const rowOccupancy = [[], [], [], [], [], []]; // 6 rows: 3 above + 3 below

      // Character width estimation (approximate pixels per character for font-size: 10, font-weight: 600)
      const charWidth = 10;
      const labelPadding = 35;

      // Sort genes by their center position (left to right)
      const sortedGenes = [...genes].sort((a, b) => {
        const centerA = (a.start + a.end) / 2;
        const centerB = (b.start + b.end) / 2;
        return centerA - centerB;
      });

      // Assign each gene to the first available row
      sortedGenes.forEach((gene) => {
        const geneCenter = (gene.start + gene.end) / 2;
        const pixelX = this.scalePosition(geneCenter);
        const labelWidth = gene.symbol.length * charWidth + labelPadding;
        const labelStart = pixelX - labelWidth / 2;
        const labelEnd = pixelX + labelWidth / 2;

        // Try to find a row without collision
        let assignedRow = -1;
        for (let row = 0; row < 6; row++) {
          // Check if this position collides with any existing labels in this row
          const hasCollision = rowOccupancy[row].some((occupied) => {
            return labelEnd >= occupied.start && labelStart <= occupied.end;
          });

          if (!hasCollision) {
            assignedRow = row;
            break;
          }
        }

        // If all rows have collisions, find the row with the most space (least overlap)
        if (assignedRow === -1) {
          let minOverlap = Infinity;
          for (let row = 0; row < 6; row++) {
            let totalOverlap = 0;
            rowOccupancy[row].forEach((occupied) => {
              const overlapStart = Math.max(labelStart, occupied.start);
              const overlapEnd = Math.min(labelEnd, occupied.end);
              if (overlapStart < overlapEnd) {
                totalOverlap += overlapEnd - overlapStart;
              }
            });
            if (totalOverlap < minOverlap) {
              minOverlap = totalOverlap;
              assignedRow = row;
            }
          }
        }

        // Assign to this row and mark the region as occupied
        assignments[gene.symbol] = assignedRow;
        rowOccupancy[assignedRow].push({ start: labelStart, end: labelEnd });
      });

      return assignments;
    },
  },
  watch: {
    // Update SVG width when view mode changes (e.g., switching to region view)
    effectiveViewMode() {
      this.$nextTick(() => {
        this.updateSVGWidth();
      });
    },
    // The pan limits follow the plot size; otherwise it jumps on the next drag.
    plotSize: {
      handler: 'updatePanLimits',
      flush: 'post',
    },
  },
  async mounted() {
    this.updateSVGWidth();
    window.addEventListener('resize', this.updateSVGWidth);
    this.initializeD3Zoom();

    // Fetch chr17q12 genes from API
    await this.fetchChr17q12Genes();
  },
  beforeUnmount() {
    window.removeEventListener('resize', this.updateSVGWidth);
  },
  methods: {
    async fetchChr17q12Genes() {
      try {
        this.loading = true;
        this.apiError = null;

        window.logService.info('Fetching chr17q12 genes from API');

        // Fetch genes in the 17q12 region (36.0-39.9 Mb)
        const response = await getReferenceGenomicRegion('17:36000000-39900000', 'GRCh38');

        if (response.data && response.data.genes && response.data.genes.length > 0) {
          // Map API gene data to component format and filter for clinical relevance
          const MIN_GENE_SIZE = 10000; // 10kb minimum size

          this.chr17q12Genes = response.data.genes
            .map((gene) => ({
              symbol: gene.symbol,
              name: gene.name,
              start: gene.start,
              end: gene.end,
              size: gene.end - gene.start + 1,
              strand: gene.strand,
              biotype: gene.extra_data?.biotype || 'protein_coding',
              transcriptId: gene.extra_data?.transcript_id || null,
              mim: gene.extra_data?.mim || null,
              function: gene.extra_data?.function || null,
              phenotype: gene.extra_data?.phenotype || null,
              clinicalSignificance: gene.extra_data?.clinical_significance || 'unknown',
              color: gene.extra_data?.color || '#90CAF9',
            }))
            .filter((gene) => {
              // Filter 1: Protein-coding genes only (exclude lncRNA, miRNA, etc.)
              const isProteinCoding = gene.biotype === 'protein_coding';

              // Filter 2: Has approved gene symbol (not ENSG* novel transcript)
              const hasApprovedSymbol = !gene.symbol.startsWith('ENSG');

              // Filter 3: Minimum size of 10kb to reduce clutter
              const meetsMinSize = gene.size >= MIN_GENE_SIZE;

              return isProteinCoding && hasApprovedSymbol && meetsMinSize;
            });

          window.logService.info('Successfully loaded chr17q12 genes from API (filtered)', {
            totalGenes: response.data.genes.length,
            filteredGenes: this.chr17q12Genes.length,
            filter: 'protein-coding, approved symbols, >10kb',
          });
        } else {
          window.logService.warn('No genes returned from API for 17q12 region');
        }
      } catch (error) {
        // 404 errors are expected when reference data isn't populated - don't log as error
        const is404 = error.response?.status === 404;
        if (is404) {
          window.logService.debug('Reference data not available for chr17q12 genes (expected)', {
            status: error.response?.status,
          });
        } else {
          this.apiError = error.message;
          window.logService.warn('Failed to fetch chr17q12 genes from API, using empty array', {
            error: error.message,
          });
        }
        // Keep empty array - component will still work but CNV mode won't show genes
      } finally {
        this.loading = false;
      }
    },
    updateSVGWidth() {
      if (this.$refs.svgContainer) {
        const containerWidth = this.$refs.svgContainer.clientWidth;
        // CNV view always fits the container. The detailed gene view normally
        // uses a wider 800px canvas for legibility, but on narrow screens that
        // overflows/clips, so fit the container there and let users zoom/pan
        // for detail (the component already provides zoom controls).
        const fitToContainer = this.effectiveViewMode === 'cnv' || containerWidth < 768;
        const minWidth = fitToContainer ? containerWidth : 800;
        this.svgWidth = Math.max(containerWidth, minWidth);
      }
    },
    scalePosition(genomicPosition) {
      // Use visible range when zoomed, full range otherwise
      const geneLength = this.visibleGeneEnd - this.visibleGeneStart;
      const svgLength = this.svgWidth - this.margin.left - this.margin.right;
      const relativePosition = (genomicPosition - this.visibleGeneStart) / geneLength;
      return this.margin.left + relativePosition * svgLength;
    },
    cnvBarY(index) {
      return this.hnf1bTrackY + this.exonHeight / 2 + 10 + index * 20;
    },
    getGeneLabelRow(index, gene) {
      // Use cached row assignments calculated in computed property
      if (!this.geneLabelRowAssignments) return index % 6;
      return this.geneLabelRowAssignments[gene.symbol] || 0;
    },
    getGeneLabelYPosition(row) {
      // Calculate Y position for gene label based on row
      // Rows 0-2: Above gene track (top to bottom)
      // Rows 3-5: Below gene track (directly below gene boxes which end at centerY - 40)
      const rowSpacing = 15; // Vertical spacing between rows

      if (row < 3) {
        // Above gene track: row 0 is furthest up, row 2 is closest to gene
        return this.centerY - 70 - (2 - row) * rowSpacing;
      } else {
        // Below gene track: Start at centerY - 30 (10px below gene boxes which end at centerY - 40)
        // row 3 is closest to gene, row 5 is furthest down
        return this.centerY - 30 + (row - 3) * rowSpacing;
      }
    },
    getGeneLabelLineEndY(row) {
      // Calculate Y position for end of connecting line
      const rowSpacing = 15;

      if (row < 3) {
        // Above gene track: line goes up from gene
        return this.centerY - 65 - (2 - row) * rowSpacing;
      } else {
        // Below gene track: line goes down from gene bottom (centerY - 40) to label
        return this.centerY - 35 + (row - 3) * rowSpacing;
      }
    },
    extractVariantPosition(variant) {
      // For ranges, return the midpoint
      if (isRangeVariant(variant)) {
        const details = this.getCNVDetails(variant);
        if (details) {
          return (parseInt(details.start) + parseInt(details.end)) / 2;
        }
      }

      // Parse from HG38 coordinate
      if (variant.hg38) {
        // Format: "chr17-36098063-C-T" or "17:36459258-37832869:DEL"
        const snvMatch = variant.hg38.match(/chr\d+-(\d+)-/);
        if (snvMatch) return parseInt(snvMatch[1]);

        const cnvMatch = variant.hg38.match(/:(\d+)-(\d+):/);
        if (cnvMatch) return (parseInt(cnvMatch[1]) + parseInt(cnvMatch[2])) / 2;
      }

      return null;
    },
    // Delegate to utility functions
    isIndel(variant) {
      return isVariantIndel(variant);
    },
    isSpliceVariant(variant) {
      return isVariantSpliceVariant(variant);
    },
    getIndelDetails(variant) {
      return getIndelDetailsUtil(variant);
    },
    getExonColor(exon) {
      return getExonColorUtil(exon);
    },
    getVariantColor(variant) {
      // Mode-aware fill: ACMG classification ⇄ molecular-consequence (type).
      return getVariantColorByMode(variant, this.filterState);
    },
    getCNVColor(cnv) {
      // In "Type" colour mode, fall back to the structural loss/gain palette
      // when a CNV record lacks an explicit molecular_consequence so the bar is
      // never an ambiguous grey; otherwise defer to the shared mode-aware logic.
      if (
        this.filterState.coloringMode === 'consequence' &&
        !cnv.molecular_consequence &&
        cnv.cnvType
      ) {
        return getCNVColorUtil(cnv.cnvType);
      }
      return getVariantColorByMode(cnv, this.filterState);
    },
    getCNVDisplayCoords(cnv) {
      // Clamp CNV coordinates to VISIBLE region (not fixed gene boundaries)
      // In CNV mode, visible range is the full 17q12 region
      // In gene mode, visible range is just the HNF1B gene
      const clampedStart = Math.max(cnv.start, this.visibleGeneStart);
      const clampedEnd = Math.min(cnv.end, this.visibleGeneEnd);

      const x = this.scalePosition(clampedStart);
      const width = this.scalePosition(clampedEnd) - x;

      return {
        x: Math.max(x, this.margin.left), // Ensure x is within left margin
        width: Math.max(width, 0), // Ensure width is non-negative
      };
    },
    formatCoordinate(pos) {
      return formatCoordinateUtil(pos);
    },
    // Utility functions imported from utils
    extractCNotation,
    extractPNotation,
    getCNVDetails,
    formatSize,
    showExonTooltip(event, exon) {
      this.updateTooltipPosition(event);
      this.tooltipContent = { type: 'exon', data: exon };
      this.tooltipVisible = true;
    },
    showVariantTooltip(event, variant) {
      this.updateTooltipPosition(event);
      this.tooltipContent = { type: 'variant', data: variant };
      this.tooltipVisible = true;
    },
    showGeneTooltip(event, gene) {
      this.updateTooltipPosition(event);
      this.tooltipContent = { type: 'gene', data: gene };
      this.tooltipVisible = true;
    },
    updateTooltipPosition(event) {
      const pos = calculateTooltipPosition(event);
      this.tooltipX = pos.x;
      this.tooltipY = pos.y;
    },
    hideTooltip() {
      this.tooltipVisible = false;
      this.tooltipContent = null;
    },
    handleVariantClick(variant) {
      this.$emit('variant-clicked', variant);
    },
    handleExonClick(exon) {
      // Toggle zoom: if already zoomed to this exon, zoom out
      if (this.zoomedExon?.number === exon.number) {
        this.zoomedExon = null;
      } else {
        this.zoomedExon = exon;
      }
    },
    zoomIn() {
      if (this.d3Zoom && this.$refs.geneSvg) {
        const svg = d3.select(this.$refs.geneSvg);

        // Get current transform
        const currentTransform = d3.zoomTransform(this.$refs.geneSvg);

        // Calculate new scale
        const newScale = Math.min(currentTransform.k * 1.3, 10);

        // Viewport center in screen coordinates
        const viewportCenterX = this.svgWidth / 2;
        const viewportCenterY = this.dynamicSvgHeight / 2;

        // Calculate the point in data coordinates that's currently at viewport center
        // currentTransform: x' = k * x + tx, so x = (x' - tx) / k
        const dataCenterX = (viewportCenterX - currentTransform.x) / currentTransform.k;
        const dataCenterY = (viewportCenterY - currentTransform.y) / currentTransform.k;

        // New transform: keep the same data point at viewport center with new scale
        // viewportCenterX = newScale * dataCenterX + newTx
        // newTx = viewportCenterX - newScale * dataCenterX
        const newTx = viewportCenterX - newScale * dataCenterX;
        const newTy = viewportCenterY - newScale * dataCenterY;

        const transform = d3.zoomIdentity.translate(newTx, newTy).scale(newScale);

        svg.transition().duration(300).call(this.d3Zoom.transform, transform);
      }
    },
    zoomOut() {
      if (this.d3Zoom && this.$refs.geneSvg) {
        const svg = d3.select(this.$refs.geneSvg);

        // Get current transform
        const currentTransform = d3.zoomTransform(this.$refs.geneSvg);

        // Calculate new scale
        const newScale = Math.max(currentTransform.k / 1.3, 1);

        // Viewport center in screen coordinates
        const viewportCenterX = this.svgWidth / 2;
        const viewportCenterY = this.dynamicSvgHeight / 2;

        // Calculate the point in data coordinates that's currently at viewport center
        const dataCenterX = (viewportCenterX - currentTransform.x) / currentTransform.k;
        const dataCenterY = (viewportCenterY - currentTransform.y) / currentTransform.k;

        // New transform: keep the same data point at viewport center with new scale
        const newTx = viewportCenterX - newScale * dataCenterX;
        const newTy = viewportCenterY - newScale * dataCenterY;

        const transform = d3.zoomIdentity.translate(newTx, newTy).scale(newScale);

        svg.transition().duration(300).call(this.d3Zoom.transform, transform);
      }
    },
    resetZoom() {
      this.zoomedExon = null; // Reset exon zoom
      if (this.d3Zoom && this.$refs.geneSvg) {
        const svg = d3.select(this.$refs.geneSvg);
        this.d3Zoom.transform(svg.transition().duration(500), d3.zoomIdentity);
      }
    },
    initializeD3Zoom() {
      if (!this.$refs.geneSvg) return;

      const svg = d3.select(this.$refs.geneSvg);
      const g = svg.select('#zoom-group');

      // Create zoom behavior with constraints
      this.d3Zoom = d3
        .zoom()
        .scaleExtent([1, 10]) // Min 1x, Max 10x zoom
        .filter((event) => this.isPlotGesture(event))
        .on('zoom', (event) => {
          this.d3Transform = event.transform;
          g.attr('transform', event.transform);
          this.zoomLevel = event.transform.k; // Update zoomLevel for display
        });

      // Apply zoom behavior to SVG
      svg.call(this.d3Zoom);

      this.updatePanLimits();
    },
    /** Which gestures the plot takes; everything else is left to the page. */
    isPlotGesture(event) {
      if (event.type === 'wheel') return isWheelZoom(event, this.$refs.geneSvg);
      // At full view there is nothing to pan, so one finger scrolls the page.
      if (event.touches?.length === 1 && this.zoomLevel === 1) return false;
      return !event.ctrlKey && !event.button;
    },
    /** Keep panning inside the plot, also for the current position. */
    updatePanLimits() {
      if (!this.d3Zoom || !this.$refs.geneSvg) return;
      this.d3Zoom.translateExtent([[0, 0], this.plotSize]);
      if (this.zoomLevel > 1) {
        this.d3Zoom.translateBy(d3.select(this.$refs.geneSvg), 0, 0);
      }
    },
    handleKeyboardShortcuts(event) {
      if (!isPlainKey(event)) return;

      if (event.key === '+' || event.key === '=') {
        event.preventDefault();
        this.zoomIn();
      } else if (event.key === '-' || event.key === '_') {
        event.preventDefault();
        this.zoomOut();
      } else if (event.key === '0') {
        event.preventDefault();
        this.resetZoom();
      }
    },
    formatCNVSize() {
      if (!this.rangeVariants.length) return '';
      const cnv = this.rangeVariants[0];
      return formatSize(cnv.size);
    },
    formatRegionSize() {
      return formatSize(this.chr17q12Region.size);
    },
  },
};
</script>

<style scoped>
.gene-viz-card {
  margin-bottom: 16px;
}

.legend-container {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.filter-indicator {
  display: flex;
  align-items: center;
  color: rgb(var(--v-theme-primary));
}

.svg-container {
  width: 100%;
  overflow-x: visible;
}

.gene-visualization {
  border: 1px solid rgba(var(--v-theme-on-surface), 0.12);
  border-radius: 4px;
  background-color: rgb(var(--v-theme-surface));
  display: block;
}

.gene-visualization:focus-visible {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: 2px;
}

.chromosome-label {
  font-size: 14px;
  font-weight: 600;
  fill: rgb(var(--v-theme-on-surface));
}

.coordinate-label {
  font-size: 11px;
  fill: rgba(var(--v-theme-on-surface), 0.75);
}

.exon-label {
  font-size: 10px;
  font-weight: 600;
  fill: rgb(var(--v-theme-on-surface));
  pointer-events: none;
}

.exon-rect {
  cursor: pointer;
  transition: all 0.3s ease;
}

.exon-rect:hover {
  opacity: 0.8;
  filter: brightness(1.1);
}

.exon-rect.exon-zoomed {
  filter: drop-shadow(0 0 6px rgba(255, 111, 0, 0.8));
  animation: pulse-zoom 2s ease-in-out infinite;
}

@keyframes pulse-zoom {
  0%,
  100% {
    filter: drop-shadow(0 0 6px rgba(255, 111, 0, 0.8));
  }
  50% {
    filter: drop-shadow(0 0 12px rgba(255, 111, 0, 1));
  }
}

.zoom-indicator-label {
  font-size: 11px;
  font-weight: 600;
}

.variant-circle {
  cursor: pointer;
  transition: opacity 0.2s;
}

.variant-circle:hover {
  opacity: 0.9;
}

.current-variant {
  filter: drop-shadow(0 0 8px rgba(156, 39, 176, 0.6));
}

.cnv-rect {
  cursor: pointer;
  transition: opacity 0.2s;
}

.cnv-rect:hover {
  opacity: 0.9;
}

.indel-rect {
  cursor: pointer;
  transition: all 0.2s;
}

.indel-rect:hover {
  opacity: 0.9;
  filter: brightness(1.1);
}

.indel-label-text,
.variant-label-text {
  pointer-events: none;
}

/* Text without a fill attribute is set to currentColor globally, so coloured
   labels carry one; these rules only lighten them for the dark theme. */
.v-theme--dark .indel-label-text,
.v-theme--dark .variant-label-text {
  fill: #ce93d8;
}

.custom-tooltip {
  pointer-events: none;
}

.gene-track-label {
  font-size: 12px;
  fill: rgb(var(--v-theme-on-surface));
}

.gene-rect {
  cursor: help;
  transition: opacity 0.2s;
}

.gene-rect:hover {
  opacity: 1 !important;
  filter: brightness(1.1);
}

.gene-name-label {
  pointer-events: none;
}
</style>
