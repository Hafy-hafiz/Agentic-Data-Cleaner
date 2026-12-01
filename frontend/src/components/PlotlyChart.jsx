import { useEffect, useRef } from "react";
import Plotly from "plotly.js-dist-min";

export default function PlotlyChart({ figure }) {
  const ref = useRef(null);
  useEffect(() => {
    const el = ref.current;
    Plotly.newPlot(
      el,
      figure.data,
      { ...figure.layout, title: undefined, autosize: true, height: 320,
        margin: { l: 48, r: 16, t: 12, b: 44 },
        paper_bgcolor: "rgba(0,0,0,0)" },
      { responsive: true, displaylogo: false }
    );
    return () => Plotly.purge(el);
  }, [figure]);
  return <div ref={ref} />;
}
