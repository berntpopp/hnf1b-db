<template>
  <div class="stacked-bar-chart-container" v-bind="ariaProps">
    <span :id="titleId" class="sr-only">{{ chartName }}</span>
    <span :id="descId" class="sr-only">{{ description }}</span>
    <ChartExportMenu
      :svg-el="svgEl"
      :rows="exportRows"
      :columns="exportColumns"
      :chart-name="chartName"
    />
    <p v-if="ckdSummaryMissing" class="chart-note" role="status">
      The combined count for chronic kidney disease could not be loaded. Its terms are shown
      separately; one individual can appear in more than one of them.
    </p>
    <div ref="chart" aria-hidden="true" />
    <details class="chart-data-table">
      <summary>View data as table</summary>
      <table>
        <thead>
          <tr>
            <th v-for="c in exportColumns" :key="c.key">{{ c.label }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in exportRows" :key="i">
            <td v-for="c in exportColumns" :key="c.key">{{ r[c.key] }}</td>
          </tr>
        </tbody>
      </table>
    </details>
  </div>
</template>

<script>
import { ref, computed } from 'vue';
import * as d3 from 'd3';
import ChartExportMenu from '@/components/analyses/ChartExportMenu.vue';
import { useChartAccessibility } from '@/composables/useChartAccessibility';
import { combineCkdFeatures, isCkdFeature } from '@/utils/aggregationConfig';
import { em, renderLines, strong } from '@/utils/tooltip';

const toRow = (feature) => ({
  feature: feature.label,
  hpo_id: feature.details?.hpo_id ?? '',
  present: feature.details?.present_count ?? 0,
  absent: feature.details?.absent_count ?? 0,
  not_reported: feature.details?.not_reported_count ?? 0,
});

export default {
  name: 'StackedBarChart',
  components: { ChartExportMenu },
  props: {
    /**
     * The data to be plotted.
     * Expected format (array from /by-feature endpoint):
     * [
     *   {
     *     label: string,
     *     count: number,
     *     details: {
     *       hpo_id: string,
     *       present_count: number,
     *       absent_count: number,
     *       not_reported_count: number
     *     }
     *   },
     *   ...
     * ]
     */
    chartData: {
      type: Array,
      default: () => [],
    },
    /**
     * Distinct individuals with any CKD term, from /aggregate/ckd-summary:
     * { present, absent, not_reported, total }. Null if it could not be loaded;
     * the chart then shows the CKD terms separately and says why.
     */
    ckdSummary: {
      type: Object,
      default: null,
    },
    displayLimit: {
      type: Number,
      default: 20,
    },
    width: {
      type: Number,
      default: 1000,
    },
    height: {
      type: Number,
      default: 600,
    },
    margin: {
      type: Object,
      default: () => ({ top: 40, right: 150, bottom: 60, left: 300 }),
    },
    // Color palette for the subgroups: Present, Absent, Not Reported
    colorRange: {
      type: Array,
      default: () => ['#4CAF50', '#F44336', '#9E9E9E'], // Green, Red, Gray
    },
    chartName: { type: String, default: 'Phenotypic features' },
  },
  setup(props) {
    const svgEl = ref(null);
    const shownFeatures = computed(() =>
      combineCkdFeatures(props.chartData ?? [], props.ckdSummary).slice(0, props.displayLimit)
    );
    const exportRows = computed(() => shownFeatures.value.map(toRow));
    const ckdSummaryMissing = computed(
      () => !props.ckdSummary && shownFeatures.value.some(isCkdFeature)
    );
    const exportColumns = [
      { key: 'feature', label: 'Feature' },
      { key: 'present', label: 'Present' },
      { key: 'absent', label: 'Absent' },
      { key: 'not_reported', label: 'Not reported' },
    ];
    const summary = computed(() => {
      const rows = exportRows.value;
      if (!rows.length) return `${props.chartName}: no data.`;
      const top = rows
        .slice(0, 5)
        .map((r) => `${r.feature}: ${r.present} present, ${r.absent} absent`);
      const tail =
        rows.length > 5 ? ` and ${rows.length - 5} more, available in the data table` : '';
      return `${props.chartName} across ${rows.length} entries. ${top.join('; ')}${tail}.`;
    });
    const a11y = useChartAccessibility({ chartName: props.chartName, summary });
    return { svgEl, exportRows, exportColumns, ckdSummaryMissing, ...a11y };
  },
  watch: {
    chartData: {
      handler() {
        this.renderChart();
      },
      deep: true,
    },
    ckdSummary() {
      this.renderChart();
    },
    displayLimit() {
      this.renderChart();
    },
    // Re-render so the viewBox / internal layout track the responsive size.
    width() {
      this.renderChart();
    },
    height() {
      this.renderChart();
    },
  },
  mounted() {
    this.renderChart();
    window.addEventListener('resize', this.renderChart);
  },
  beforeUnmount() {
    window.removeEventListener('resize', this.renderChart);
  },
  methods: {
    renderChart() {
      // Remove any existing chart content.
      d3.select(this.$refs.chart).selectAll('*').remove();

      // Not loaded yet: hold the chart's box so nothing below it moves.
      d3.select(this.$refs.chart)
        .style('aspect-ratio', this.chartData ? null : `${this.width} / ${this.height}`)
        .style('max-width', this.chartData ? null : `${this.width}px`);
      if (!this.chartData) return;

      if (this.chartData.length === 0) {
        d3.select(this.$refs.chart)
          .append('div')
          .style('text-align', 'center')
          .style('padding', '40px')
          .style('opacity', 0.7)
          .text('No data available');
        return;
      }

      const { width, height, margin } = this;
      const svgWidth = width - margin.left - margin.right;
      const svgHeight = height - margin.top - margin.bottom;

      // Append the SVG element. Capture the root for export. Render fluidly via
      // CSS (width:100%; height:auto) so it scales to its container on mobile;
      // the viewBox preserves the internal coordinate system.
      const svgRoot = d3
        .select(this.$refs.chart)
        .append('svg')
        .attr('viewBox', `0 0 ${width} ${height}`)
        .attr('preserveAspectRatio', 'xMinYMin meet')
        .style('width', '100%')
        .style('height', 'auto')
        .style('max-width', `${width}px`);
      this.svgEl = svgRoot.node();
      const svg = svgRoot.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

      // Same rows as the data table and the export.
      const data = this.exportRows;

      // Define subgroups and groups.
      const subgroups = ['present', 'absent', 'not_reported'];
      const subgroupLabels = { present: 'Present', absent: 'Absent', not_reported: 'Not Reported' };
      const groups = data.map((d) => d.feature);

      // HORIZONTAL BAR CHART: Y axis for phenotypes, X axis for counts
      const y = d3.scaleBand().domain(groups).range([0, svgHeight]).padding(0.2);

      const maxX = d3.max(data, (d) => d.present + d.absent + d.not_reported);
      const x = d3.scaleLinear().domain([0, maxX]).range([0, svgWidth]).nice();

      // Add Y axis (phenotype labels)
      const yAxis = svg.append('g').call(d3.axisLeft(y));

      // Fit long phenotype labels and set font size
      yAxis
        .selectAll('text')
        .style('font-size', '13px')
        .call(this.truncateText, margin.left - 10);

      // Add X axis (counts)
      svg
        .append('g')
        .attr('transform', `translate(0, ${svgHeight})`)
        .call(d3.axisBottom(x).ticks(10))
        .append('text')
        .attr('x', svgWidth / 2)
        .attr('y', 40)
        .attr('fill', 'currentColor')
        .attr('text-anchor', 'middle')
        .style('font-weight', 'bold')
        .text('Number of Phenopackets');

      // Color scale.
      const color = d3.scaleOrdinal().domain(subgroups).range(this.colorRange);

      // Stack the data per subgroup.
      const stackedData = d3.stack().keys(subgroups)(data);

      // Create a tooltip.
      const tooltip = d3
        .select(this.$refs.chart)
        .append('div')
        .attr('class', 'tooltip')
        .style('opacity', 0)
        .style('position', 'absolute')
        .style('background-color', 'rgb(var(--v-theme-surface))')
        .style('color', 'rgb(var(--v-theme-on-surface))')
        .style('border', '1px solid rgba(var(--v-theme-on-surface), 0.2)')
        .style('padding', '10px')
        .style('border-radius', '5px')
        .style('pointer-events', 'none')
        .style('z-index', '1000')
        .style('box-shadow', '0 2px 4px rgba(0,0,0,0.2)');

      // Show the horizontal bars.
      svg
        .append('g')
        .selectAll('g')
        .data(stackedData)
        .join('g')
        .attr('fill', (d) => color(d.key))
        .selectAll('rect')
        .data((d) => d)
        .join('rect')
        .attr('y', (d) => y(d.data.feature))
        .attr('x', (d) => x(d[0]))
        .attr('width', (d) => x(d[1]) - x(d[0]))
        .attr('height', y.bandwidth())
        .style('stroke', 'rgb(var(--v-theme-surface, 255, 255, 255))')
        .attr('stroke-width', 1)
        .on('mouseover', function (event, d) {
          const subgroupName = d3.select(this.parentNode).datum().key;
          const subgroupValue = d.data[subgroupName];
          const subgroupLabel = subgroupLabels[subgroupName];

          // Calculate penetrance (present / (present + absent))
          const present = d.data.present;
          const absent = d.data.absent;
          const totalReported = present + absent;
          const penetrance =
            totalReported > 0
              ? [
                  strong(`${((present / totalReported) * 100).toFixed(1)}%`),
                  ` (${present}/${totalReported} reported)`,
                ]
              : ['not assessed'];

          renderLines(tooltip.node(), [
            [strong(d.data.feature)],
            [`${subgroupLabel}: `, strong(subgroupValue)],
            ['Penetrance: ', ...penetrance],
            [em(d.data.hpo_id)],
          ]);
          tooltip.transition().duration(200).style('opacity', 1);
          d3.select(this).style('stroke', 'currentColor').style('stroke-width', 2);
        })
        .on('mousemove', (event) => {
          const rect = this.$refs.chart.getBoundingClientRect();
          tooltip
            .style('left', event.clientX - rect.left + 10 + 'px')
            .style('top', event.clientY - rect.top - 28 + 'px');
        })
        .on('mouseleave', function () {
          tooltip.transition().duration(200).style('opacity', 0);
          d3.select(this)
            .style('stroke', 'rgb(var(--v-theme-surface, 255, 255, 255))')
            .style('stroke-width', 1);
        });

      // Add legend
      const legend = svg.append('g').attr('transform', `translate(${svgWidth + 20}, 0)`);

      const legendData = subgroups.map((key) => ({
        key,
        label: subgroupLabels[key],
      }));

      const legendItems = legend
        .selectAll('.legend-item')
        .data(legendData)
        .enter()
        .append('g')
        .attr('class', 'legend-item')
        .attr('transform', (d, i) => `translate(0, ${i * 25})`);

      legendItems
        .append('rect')
        .attr('width', 18)
        .attr('height', 18)
        .attr('fill', (d) => color(d.key))
        .style('stroke', 'rgb(var(--v-theme-surface, 255, 255, 255))')
        .attr('stroke-width', 1);

      legendItems
        .append('text')
        .attr('x', 24)
        .attr('y', 9)
        .attr('dy', '0.35em')
        .style('font-size', '12px')
        .text((d) => d.label);
    },

    /**
     * Keep each label on one line: wrapped lines collided with the next bar.
     * Over-long labels end in an ellipsis; the full name shows on hover.
     */
    truncateText(text, width) {
      text.each(function () {
        const label = d3.select(this);
        const full = label.text();
        let shown = full;
        while (shown.length > 1 && this.getComputedTextLength() > width) {
          shown = shown.slice(0, -1);
          label.text(`${shown.trimEnd()}…`);
        }
        if (shown !== full) label.append('title').text(full);
      });
    },
  },
};
</script>

<style scoped>
.stacked-bar-chart-container {
  max-width: 1200px;
  width: 100%;
  margin: auto;
  position: relative;
}
.tooltip {
  pointer-events: none;
  font-size: 14px;
}

.chart-note {
  margin: 0 0 8px;
  padding-right: 48px; /* clear of the export button */
  font-size: 14px;
  color: rgba(var(--v-theme-on-surface), 0.8);
}

.chart-data-table {
  margin-top: 16px;
  font-size: 14px;
}
.chart-data-table summary {
  cursor: pointer;
  padding: 4px 0;
  color: rgb(var(--v-theme-on-surface), 0.7);
}
.chart-data-table table {
  width: 100%;
  border-collapse: collapse;
  margin-top: 8px;
}
.chart-data-table th,
.chart-data-table td {
  padding: 4px 8px;
  border: 1px solid rgb(var(--v-theme-on-surface), 0.12);
  text-align: left;
}
</style>
