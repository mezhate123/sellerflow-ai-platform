"""编排上架草稿生成、依据核验和检查报告的应用服务."""

from sellerflow.listing.models import ListingDraftResponse, ProductSource
from sellerflow.listing.provider import ListingGenerator
from sellerflow.listing.review import review_listing, validate_grounding


class ListingDraftService:
    """生成草稿并确保它经过依据核验和本地规则检查后才返回."""

    def __init__(self, generator: ListingGenerator) -> None:
        self._generator = generator

    async def create_draft(self, source: ProductSource) -> ListingDraftResponse:
        """调用模型生成草稿, 再依次做原文依据核验和风险检查."""
        # 三个阶段顺序固定: 模型输出不能绕过原文依据核对和确定性规则.
        generated = await self._generator.generate(source)
        validate_grounding(source, generated)
        review = review_listing(generated)
        return ListingDraftResponse(
            sku=source.sku,
            target_marketplace=source.target_marketplace,
            generator_model=self._generator.model_name,
            facts=generated.facts,
            draft=generated.draft,
            review=review,
        )
