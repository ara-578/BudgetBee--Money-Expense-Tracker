(() => {
    const dataElement = document.getElementById("analytics-data");
    const chartError = document.getElementById("analytics-chart-error");
    if (!dataElement) {
        return;
    }

    if (!window.Chart) {
        if (chartError) {
            chartError.hidden = false;
        }
        console.error("BudgetBee analytics requires Chart.js to load.");
        return;
    }

    const analyticsData = JSON.parse(dataElement.textContent);
    const currencyFormat = new Intl.NumberFormat("en-IN", {
        style: "currency",
        currency: "INR",
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    });
    const compactCurrencyFormat = new Intl.NumberFormat("en-IN", {
        style: "currency",
        currency: "INR",
        notation: "compact",
        maximumFractionDigits: 1,
    });
    const chartInstances = [];
    const categoryColors = [
        "#41D69A",
        "#D9B85C",
        "#F07A75",
        "#789B86",
        "#A88C68",
        "#6F9EA0",
        "#B6A2C7",
        "#CB8968",
        "#8B9F65",
        "#7D89A8",
        "#A6B7A7",
        "#C1747D",
    ];

    const readPalette = () => {
        const styles = getComputedStyle(document.documentElement);
        return {
            text: styles.getPropertyValue("--finance-ink").trim() || "#F1F4ED",
            muted: styles.getPropertyValue("--finance-muted").trim() || "#9AA79C",
            green: styles.getPropertyValue("--finance-green").trim() || "#41D69A",
            red: styles.getPropertyValue("--finance-red").trim() || "#F07A75",
            border: styles.getPropertyValue("--finance-border").trim() || "#303B32",
        };
    };

    const formatDate = (isoDate, options) => {
        const [year, month, day] = isoDate.split("-").map(Number);
        return new Intl.DateTimeFormat("en-IN", options).format(
            new Date(year, month - 1, day)
        );
    };

    const palette = readPalette();
    Chart.defaults.color = palette.muted;
    Chart.defaults.font.family = '"DM Sans", "Sora", Arial, sans-serif';
    Chart.defaults.plugins.legend.labels.usePointStyle = true;

    const registerChart = (canvas, configuration) => {
        if (!canvas) {
            return;
        }
        const existingChart = Chart.getChart(canvas);
        if (existingChart) {
            existingChart.destroy();
        }
        chartInstances.push(new Chart(canvas, configuration));
    };

    const commonLegend = {
        position: "bottom",
        labels: {
            color: palette.muted,
            padding: 18,
            usePointStyle: true,
        },
    };

    const monthlyCanvas = document.querySelector(
        '[data-analytics-chart="monthly"]'
    );
    registerChart(monthlyCanvas, {
        type: "bar",
        data: {
            labels: analyticsData.monthly.labels,
            datasets: [
                {
                    label: "Income",
                    data: analyticsData.monthly.income,
                    backgroundColor: palette.green,
                    borderRadius: 4,
                    maxBarThickness: 26,
                },
                {
                    label: "Expenses",
                    data: analyticsData.monthly.expenses,
                    backgroundColor: palette.red,
                    borderRadius: 4,
                    maxBarThickness: 26,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: commonLegend,
                tooltip: {
                    callbacks: {
                        label: (context) => (
                            `${context.dataset.label}: ${currencyFormat.format(context.parsed.y)}`
                        ),
                    },
                },
            },
            scales: {
                x: {
                    grid: { display: false },
                    ticks: { color: palette.muted },
                },
                y: {
                    beginAtZero: true,
                    grid: { color: palette.border },
                    ticks: {
                        color: palette.muted,
                        callback: (value) => compactCurrencyFormat.format(value),
                    },
                },
            },
        },
    });

    const dailyCanvas = document.querySelector(
        '[data-analytics-chart="daily"]'
    );
    registerChart(dailyCanvas, {
        type: "line",
        data: {
            labels: analyticsData.daily.labels,
            datasets: [{
                label: "Expenses",
                data: analyticsData.daily.expenses,
                borderColor: palette.red,
                backgroundColor: "rgba(240, 122, 117, 0.12)",
                borderWidth: 2,
                pointRadius: 0,
                pointHitRadius: 8,
                fill: true,
                tension: 0.25,
            }],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: commonLegend,
                tooltip: {
                    callbacks: {
                        title: (items) => items.length
                            ? formatDate(items[0].label, {
                                day: "numeric",
                                month: "long",
                                year: "numeric",
                            })
                            : "",
                        label: (context) => (
                            `Expenses: ${currencyFormat.format(context.parsed.y)}`
                        ),
                    },
                },
            },
            scales: {
                x: {
                    grid: { display: false },
                    ticks: {
                        autoSkip: true,
                        color: palette.muted,
                        maxRotation: 0,
                        maxTicksLimit: 12,
                        callback: (_value, index) => {
                            const label = analyticsData.daily.labels[index];
                            return label
                                ? formatDate(label, { day: "2-digit", month: "short" })
                                : "";
                        },
                    },
                },
                y: {
                    beginAtZero: true,
                    grid: { color: palette.border },
                    ticks: {
                        color: palette.muted,
                        callback: (value) => compactCurrencyFormat.format(value),
                    },
                },
            },
        },
    });

    const categoryCanvas = document.querySelector(
        '[data-analytics-chart="categories"]'
    );
    registerChart(categoryCanvas, {
        type: "doughnut",
        data: {
            labels: analyticsData.categories.labels,
            datasets: [{
                data: analyticsData.categories.amounts,
                backgroundColor: analyticsData.categories.labels.map(
                    (_label, index) => categoryColors[index % categoryColors.length]
                ),
                borderColor: getComputedStyle(document.documentElement)
                    .getPropertyValue("--finance-surface").trim() || "#171F19",
                borderWidth: 3,
                hoverOffset: 5,
            }],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: "62%",
            plugins: {
                legend: commonLegend,
                tooltip: {
                    callbacks: {
                        label: (context) => {
                            const percentage = analyticsData.categories.percentages[
                                context.dataIndex
                            ];
                            return (
                                `${context.label}: ${currencyFormat.format(context.parsed)} `
                                + `(${percentage.toFixed(2)}%)`
                            );
                        },
                    },
                },
            },
        },
    });

    const updateChartTheme = () => {
        const nextPalette = readPalette();
        Chart.defaults.color = nextPalette.muted;
        chartInstances.forEach((chart) => {
            const scales = chart.options.scales || {};
            Object.keys(scales).forEach((scaleName) => {
                const scale = scales[scaleName];
                scale.ticks.color = nextPalette.muted;
                if (scale.grid.display !== false) {
                    scale.grid.color = nextPalette.border;
                }
            });
            if (chart.options.plugins.legend) {
                chart.options.plugins.legend.labels.color = nextPalette.muted;
            }
            chart.update("none");
        });
    };

    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
        button.addEventListener("click", () => {
            window.requestAnimationFrame(updateChartTheme);
        });
    });
})();
