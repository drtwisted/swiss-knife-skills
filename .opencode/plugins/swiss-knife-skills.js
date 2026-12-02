import { generatedPlugin } from "./_generated.js";

export default function plugin(ctx) {
  const base = typeof generatedPlugin === "function" ? generatedPlugin(ctx) : generatedPlugin;
  return {
    ...base,
  };
}
