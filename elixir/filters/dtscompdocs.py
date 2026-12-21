import re
from urllib.parse import quote

from .utils import Filter, FilterContext, decode_number, encode_number


# Filter for DT compatible strings in documentation (B family) files
# syscon
# Example: linux/v6.9.4/source/Documentation/devicetree/bindings/thermal/brcm,avs-ro-thermal.yaml#L17
# Note that this also finds strings in comments, descriptions and other potentially unrelated properties
class DtsCompDocsFilter(Filter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.dtscompB = []

    def check_if_applies(self, ctx) -> bool:
        return (
            super().check_if_applies(ctx)
            and ctx.query.dts_comp_support
            and ctx.filepath.startswith("/Documentation/devicetree/bindings")
        )

    def transform_raw_code(self, ctx, code: str) -> str:
        def keep_dtscomp_b(m):
            text = m.group(1)

            if ctx.query.dts_comp_exists(quote(text)):
                self.dtscompB.append(text)
                return f"__KEEPDTSCOMPB__{encode_number(len(self.dtscompB))}"
            else:
                return m.group(0)

        return re.sub(r"([\w-]+,?[\w-]+)", keep_dtscomp_b, code, flags=re.MULTILINE)

    def untransform_formatted_code(self, ctx: FilterContext, html: str) -> str:
        def replace_dtscomp_b(m):
            i = self.dtscompB[decode_number(m.group(1)) - 1]

            return f'<a class="ident" href="{ctx.get_ident_url(i, "B")}">{i}</a>'

        return re.sub("__KEEPDTSCOMPB__([A-J]+)", replace_dtscomp_b, html, flags=re.MULTILINE)
