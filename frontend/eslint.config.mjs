// 화면 코드의 정적 검사 규칙과 빌드 결과물 제외 범위를 관리한다.
import eslint from "@eslint/js";
import { defineConfig, globalIgnores } from "eslint/config";
import tseslint from "typescript-eslint";

export default defineConfig([
  eslint.configs.recommended,
  ...tseslint.configs.recommended,
  globalIgnores([".next/**", "out/**", "next-env.d.ts"]),
]);
