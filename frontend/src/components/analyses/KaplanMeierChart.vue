<template>
  <div class="kaplan-meier-container" v-bind="ariaProps">
    <span :id="titleId" class="sr-only">{{ chartName }}</span>
    <span :id="descId" class="sr-only">{{ description }}</span>
    <ChartExportMenu
      :svg-el="svgEl"
      :rows="exportRows"
      :columns="exportColumns"
      :chart-name="chartName"
    />
    <div ref="chart" aria-hidden="true" />
    <p v-for="note in exclusionNotes" :key="note" class="chart-note">{{ note }}</p>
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

/**
 * Sentences for people the analysis had to leave out, by reason. A group whose
 * members are all left out has no curve, so its counts are in the metadata only.
 */
function describeExclusions(survivalData) {
  const byGroup =
    survivalData?.metadata?.excluded_by_group ??
    Object.fromEntries((survivalData?.groups ?? []).map((g) => [g.name, g]));
  const reasons = {
    excluded_unknown_onset: 'endpoint recorded, but not the age at which it occurred',
    excluded_unknown_age: 'no recorded age at last follow-up',
  };
  return Object.entries(reasons).flatMap(([key, reason]) => {
    const counts = Object.entries(byGroup).filter(([, counted]) => counted?.[key] > 0);
    if (!counts.length) return [];
    const list = counts.map(([name, counted]) => `${name}: ${counted[key]}`).join(', ');
    return [`Left out (${reason}): ${list}.`];
  });
}

export default {
  name: 'KaplanMeierChart',
  components: { ChartExportMenu },
  props: {
    survivalData: {
      type: Object,
      default: () => null,
    },
    width: {
      type: Number,
      default: 1200,
    },
    height: {
      type: Number,
      default: 450,
    },
    margin: {
      type: Object,
      default: () => ({ top: 60, right: 100, bottom: 60, left: 80 }),
    },
    chartName: { type: String, default: 'Renal survival curve' },
  },
  setup(props) {
    const svgEl = ref(null);

    const exportRows = computed(() => {
      const groups = props.survivalData?.groups ?? [];
      const rows = [];
      for (const g of groups) {
        for (const point of g.survival_data ?? []) {
          rows.push({
            group: g.name,
            time: point.time,
            survival:
              typeof point.survival_probability === 'number'
                ? point.survival_probability.toFixed(3)
                : point.survival_probability,
            ci_lower: typeof point.ci_lower === 'number' ? point.ci_lower.toFixed(3) : '',
            ci_upper: typeof point.ci_upper === 'number' ? point.ci_upper.toFixed(3) : '',
            at_risk: point.at_risk ?? '',
            events: point.events ?? '',
            censored: point.censored ?? '',
          });
        }
      }
      return rows;
    });

    const exportColumns = [
      { key: 'group', label: 'Group' },
      { key: 'time', label: 'Time (years)' },
      { key: 'survival', label: 'Survival probability' },
      { key: 'ci_lower', label: '95% CI lower' },
      { key: 'ci_upper', label: '95% CI upper' },
      { key: 'at_risk', label: 'N at risk' },
      { key: 'events', label: 'Events' },
      { key: 'censored', label: 'Censored' },
    ];

    const exclusionNotes = computed(() => describeExclusions(props.survivalData));

    const summary = computed(() => {
      const groups = props.survivalData?.groups ?? [];
      if (!groups.length) return `${props.chartName}: no data.`;
      const parts = groups.map((g) => {
        const points = g.survival_data ?? [];
        const last = points[points.length - 1];
        const lastSurvival =
          last && typeof last.survival_probability === 'number'
            ? last.survival_probability.toFixed(3)
            : 'unknown';
        const median = points.find((p) => p.survival_probability <= 0.5);
        const medianText = median ? `median ${median.time.toFixed(1)}y` : 'median not reached';
        return `${g.name} (n=${g.n}, ${g.events} events, ${medianText}, final S(t)=${lastSurvival})`;
      });
      const endpoint = props.survivalData?.endpoint
        ? ` Endpoint: ${props.survivalData.endpoint}.`
        : '';
      return [`${props.chartName}.${endpoint} ${parts.join('; ')}.`, ...exclusionNotes.value].join(
        ' '
      );
    });

    const a11y = useChartAccessibility({ chartName: props.chartName, summary });
    return { svgEl, exportRows, exportColumns, exclusionNotes, ...a11y };
  },
  watch: {
    survivalData: {
      handler() {
        this.renderChart();
      },
      deep: true,
    },
    // Re-render so axis ticks / labels stay legible when the responsive size changes.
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
      d3.select(this.$refs.chart).selectAll('*').remove();

      if (
        !this.survivalData ||
        !this.survivalData.groups ||
        this.survivalData.groups.length === 0
      ) {
        d3.select(this.$refs.chart)
          .append('div')
          .style('text-align', 'center')
          .style('padding', '40px')
          .style('opacity', 0.7)
          .text('No survival data available');
        return;
      }

      const { width, height, margin } = this;
      const svgWidth = width - margin.left - margin.right;
      const svgHeight = height - margin.top - margin.bottom;

      // Render fluidly via CSS (width:100%; height:auto) so the SVG scales to
      // its container on mobile; the viewBox keeps the internal coordinates.
      const svgRoot = d3
        .select(this.$refs.chart)
        .append('svg')
        .attr('viewBox', `0 0 ${width} ${height}`)
        .attr('preserveAspectRatio', 'xMinYMin meet')
        .style('width', '100%')
        .style('height', 'auto')
        .style('max-width', `${width}px`);
      this.svgEl = typeof svgRoot.node === 'function' ? svgRoot.node() : null;
      const svg = svgRoot.append('g').attr('transform', `translate(${margin.left},${margin.top})`);

      const groups = this.survivalData.groups;

      // Find max time across all groups for x-axis
      const maxTime = d3.max(groups, (g) => d3.max(g.survival_data, (d) => d.time));

      // X scale for time (years)
      const x = d3.scaleLinear().domain([0, maxTime]).range([0, svgWidth]).nice();

      // Y scale for survival probability (0-1)
      const y = d3.scaleLinear().domain([0, 1]).range([svgHeight, 0]);

      // Color scale for groups
      const colorScale = d3.scaleOrdinal(d3.schemeCategory10);

      // Add grid lines for easier reading
      // Horizontal grid lines (for survival probability percentages)
      svg
        .append('g')
        .attr('class', 'grid')
        .call(d3.axisLeft(y).ticks(10).tickSize(-svgWidth).tickFormat(''))
        .selectAll('line')
        .style('stroke', 'currentColor')
        .style('stroke-opacity', 0.15)
        .style('stroke-dasharray', '2,2');

      // Vertical grid lines (for time points)
      svg
        .append('g')
        .attr('class', 'grid')
        .attr('transform', `translate(0,${svgHeight})`)
        .call(d3.axisBottom(x).ticks(10).tickSize(-svgHeight).tickFormat(''))
        .selectAll('line')
        .style('stroke', 'currentColor')
        .style('stroke-opacity', 0.15)
        .style('stroke-dasharray', '2,2');

      // Draw survival curves for each group
      const allEventMarkers = []; // Collect all event markers to draw on top layer

      groups.forEach((group, groupIndex) => {
        const color = colorScale(groupIndex);
        const data = group.survival_data;

        // Create step function line generator
        const line = d3
          .line()
          .x((d) => x(d.time))
          .y((d) => y(d.survival_probability))
          .curve(d3.curveStepAfter);

        // Draw confidence interval band (shaded area)
        if (data.some((d) => d.ci_lower !== undefined && d.ci_upper !== undefined)) {
          const areaLower = d3
            .area()
            .x((d) => x(d.time))
            .y0((d) => y(d.ci_lower))
            .y1((d) => y(d.ci_upper))
            .curve(d3.curveStepAfter);

          svg
            .append('path')
            .datum(data)
            .attr('class', `confidence-band-${groupIndex}`)
            .attr('fill', color)
            .attr('fill-opacity', 0.15)
            .attr('stroke', 'none')
            .attr('d', areaLower);
        }

        // Draw the survival curve
        svg
          .append('path')
          .datum(data)
          .attr('class', `survival-curve-${groupIndex}`)
          .attr('fill', 'none')
          .attr('stroke', color)
          .attr('stroke-width', 2.5)
          .attr('d', line);

        // Add censoring markers (vertical ticks at censored time points)
        const censoredPoints = data.filter((d) => d.censored > 0);
        svg
          .selectAll(`.censored-marker-${groupIndex}`)
          .data(censoredPoints)
          .enter()
          .append('line')
          .attr('class', `censored-marker-${groupIndex}`)
          .attr('x1', (d) => x(d.time))
          .attr('x2', (d) => x(d.time))
          .attr('y1', (d) => y(d.survival_probability) - 8)
          .attr('y2', (d) => y(d.survival_probability) + 8)
          .attr('stroke', color)
          .attr('stroke-width', 2);

        // Collect event markers for this group (will be drawn on top layer)
        const eventPoints = data.filter((d) => d.events > 0 && d.time > 0);
        eventPoints.forEach((d) => {
          allEventMarkers.push({ data: d, color, groupIndex, groupName: group.name });
        });
      });

      // Add median survival lines (50% survival point) for each group
      groups.forEach((group, groupIndex) => {
        const color = colorScale(groupIndex);
        const data = group.survival_data;

        // Find the first time point where survival drops to or below 50%
        const medianPoint = data.find((d) => d.survival_probability <= 0.5);

        if (medianPoint) {
          const medianTime = medianPoint.time;

          // Draw vertical dotted line from x-axis to the curve
          svg
            .append('line')
            .attr('class', `median-vertical-${groupIndex}`)
            .attr('x1', x(medianTime))
            .attr('x2', x(medianTime))
            .attr('y1', y(0))
            .attr('y2', y(0.5))
            .attr('stroke', color)
            .attr('stroke-width', 1.5)
            .attr('stroke-dasharray', '5,5')
            .attr('opacity', 0.7);

          // Draw horizontal dotted line from y-axis to the curve
          svg
            .append('line')
            .attr('class', `median-horizontal-${groupIndex}`)
            .attr('x1', 0)
            .attr('x2', x(medianTime))
            .attr('y1', y(0.5))
            .attr('y2', y(0.5))
            .attr('stroke', color)
            .attr('stroke-width', 1.5)
            .attr('stroke-dasharray', '5,5')
            .attr('opacity', 0.7);

          // Add small circle at the intersection point
          svg
            .append('circle')
            .attr('class', `median-point-${groupIndex}`)
            .attr('cx', x(medianTime))
            .attr('cy', y(0.5))
            .attr('r', 4)
            .attr('fill', color)
            .style('stroke', 'rgb(var(--v-theme-surface, 255, 255, 255))')
            .attr('stroke-width', 1.5)
            .attr('opacity', 0.8);

          // Median time label above the point; stacked per group so close
          // medians don't overlap, with a surface halo to stay legible on curves.
          svg
            .append('text')
            .attr('class', `median-label-${groupIndex}`)
            .attr('x', x(medianTime))
            .attr('y', y(0.5) - 10 - groupIndex * 14)
            .attr('text-anchor', 'middle')
            .attr('font-size', '11px')
            .attr('font-weight', 'bold')
            .attr('fill', color)
            .style('paint-order', 'stroke')
            .style('stroke', 'rgb(var(--v-theme-surface, 255, 255, 255))')
            .style('stroke-width', 3)
            .text(`${medianTime.toFixed(1)}y`);
        }
      });

      // Draw all event markers on top layer (after all curves are drawn)
      // This ensures they're always accessible for hovering
      allEventMarkers.forEach(({ data: d, color, groupIndex, groupName }) => {
        svg
          .append('circle')
          .attr('class', `event-marker-${groupIndex}`)
          .attr('cx', x(d.time))
          .attr('cy', y(d.survival_probability))
          .attr('r', 4)
          .attr('fill', color)
          .style('stroke', 'rgb(var(--v-theme-surface, 255, 255, 255))')
          .attr('stroke-width', 1.5)
          .style('cursor', 'pointer')
          .on('mouseover', function (_event) {
            d3.select(this).attr('r', 6);

            // Build tooltip text with group name and confidence interval
            let tooltipText = `${groupName}: Time: ${d.time}y, S(t): ${d.survival_probability.toFixed(3)}`;
            if (d.ci_lower !== undefined && d.ci_upper !== undefined) {
              tooltipText += `, 95% CI: [${d.ci_lower.toFixed(3)}, ${d.ci_upper.toFixed(3)}]`;
            }
            tooltipText += `, n=${d.at_risk}`;

            svg
              .append('text')
              .attr('class', 'hover-text')
              .attr('x', x(d.time) + 10)
              .attr('y', y(d.survival_probability) - 10)
              .text(tooltipText)
              .attr('font-size', '12px')
              .attr('fill', 'currentColor')
              .attr('font-weight', 'bold');
          })
          .on('mouseout', function () {
            d3.select(this).attr('r', 4);
            svg.selectAll('.hover-text').remove();
          });
      });

      // X axis
      svg
        .append('g')
        .attr('transform', `translate(0,${svgHeight})`)
        .call(d3.axisBottom(x).ticks(10))
        .selectAll('text')
        .style('font-size', '11px');

      // Y axis
      svg
        .append('g')
        .call(
          d3
            .axisLeft(y)
            .ticks(10)
            .tickFormat((d) => `${(d * 100).toFixed(0)}%`)
        )
        .selectAll('text')
        .style('font-size', '11px');

      // X-axis label
      svg
        .append('text')
        .attr('x', svgWidth / 2)
        .attr('y', svgHeight + 50)
        .attr('text-anchor', 'middle')
        .style('font-size', '14px')
        .style('font-weight', 'bold')
        .text(this.getTimeAxisLabel());

      // Y-axis label
      svg
        .append('text')
        .attr('transform', 'rotate(-90)')
        .attr('x', -svgHeight / 2)
        .attr('y', -60)
        .attr('text-anchor', 'middle')
        .style('font-size', '14px')
        .style('font-weight', 'bold')
        .text('Renal Survival Probability');

      // Title
      const comparisonTitle = this.getComparisonTitle(this.survivalData.comparison_type);
      svg
        .append('text')
        .attr('x', svgWidth / 2)
        .attr('y', -40)
        .attr('text-anchor', 'middle')
        .style('font-size', '18px')
        .style('font-weight', 'bold')
        .text(`Renal Survival ${comparisonTitle}`);

      // Subtitle with endpoint
      svg
        .append('text')
        .attr('x', svgWidth / 2)
        .attr('y', -20)
        .attr('text-anchor', 'middle')
        .style('font-size', '13px')
        .style('fill', 'currentColor')
        .style('fill-opacity', 0.7)
        .text(`Endpoint: ${this.survivalData.endpoint}`);

      // Legend with group names and sample sizes (positioned inside chart in upper right)
      const legendX = svgWidth - 280; // Position from right edge
      const legendY = 20; // Position from top
      const legend = svg.append('g').attr('transform', `translate(${legendX}, ${legendY})`);

      // Add semi-transparent white background to legend
      const legendHeight = groups.length * 25 + 10;
      legend
        .append('rect')
        .attr('x', -5)
        .attr('y', -5)
        .attr('width', 270)
        .attr('height', legendHeight)
        .style('fill', 'rgb(var(--v-theme-surface, 255, 255, 255))')
        .attr('fill-opacity', 0.9)
        .attr('stroke', 'currentColor')
        .attr('stroke-opacity', 0.2)
        .attr('stroke-width', 1)
        .attr('rx', 4);

      groups.forEach((group, i) => {
        const yOffset = i * 25;
        const color = colorScale(i);

        legend
          .append('line')
          .attr('x1', 0)
          .attr('x2', 25)
          .attr('y1', yOffset + 10)
          .attr('y2', yOffset + 10)
          .attr('stroke', color)
          .attr('stroke-width', 2.5);

        legend
          .append('text')
          .attr('x', 30)
          .attr('y', yOffset + 14)
          .style('font-size', '12px')
          .text(`${group.name} (n=${group.n}, events=${group.events})`);
      });
    },

    /**
     * Reports often give the age at the examination that found the endpoint,
     * not the age at which it began, so the axis says so.
     */
    getTimeAxisLabel() {
      const atLastEncounter = /last/i.test(this.survivalData.metadata?.time_axis ?? '');
      return atLastEncounter
        ? 'Age at last clinical encounter (years)'
        : 'Age at onset or at report (years)';
    },

    getComparisonTitle(comparisonType) {
      const titles = {
        variant_type: 'By Variant Type',
        pathogenicity: 'By Pathogenicity Classification',
        disease_subtype: 'By Disease Subtype',
        protein_domain: 'By Protein Domain',
      };
      return titles[comparisonType] || comparisonType;
    },
  },
};
</script>

<style scoped>
.kaplan-meier-container {
  width: 100%;
  overflow-x: auto;
  position: relative;
}

.chart-note {
  margin: 4px 0 0;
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
