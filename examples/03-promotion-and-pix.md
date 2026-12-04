# Expired campaign, the real promotion, and the PIX rule

Case `03-promotion-and-pix`, store clock 2026-12-03T10:00:00-04:00.

**Cliente:** Ainda tem desconto de Black Friday? Estou de olho no Crafter HT-100.

> tool `list_active_promotions` {"campaign_query": "Black Friday"}
> tool `get_product_details` {"product_name": "Crafter HT-100"}

**Assistente:** Oi! A Black Friday não está ativa agora, então não tem o desconto dessa campanha.

Mas o Crafter HT-100 Folk Aço Natural está com uma promoção própria, a "Desconto Exclusivo":

- Preço original: R$ 2.399,00
- Desconto: 18%
- Preço promocional: R$ 1.967,18

Temos 3 unidades em estoque. Como o preço já é promocional, o desconto de 5% do PIX não se soma a ele (item 6.2 do nosso manual).

Quer que eu calcule as opções de parcelamento e o frete para você?

**Cliente:** E se eu pagar no PIX, ganho mais 5% em cima?

**Assistente:** Não, o desconto de 5% do PIX não vale em cima de preço promocional. As promoções não são cumulativas (item 6.2 do manual). No PIX, você paga os mesmos R$ 1.967,18, que já é o preço com 18% de desconto.

Posso calcular o parcelamento no cartão e o frete para a sua região, se você quiser. Você é de Campo Grande ou da região metropolitana?

