# Nothing matches: say what is missing, then offer what the store has

Case `04-unavailable-products`, store clock 2026-12-03T10:00:00-04:00.

**Cliente:** Tem guitarra preta?

> tool `search_products` {"category": "guitarra", "query": "preta"}
> tool `get_product_details` {"product_id": 134}
> tool `get_product_details` {"product_id": 133}
> tool `get_product_details` {"product_id": 132}

**Assistente:** Não temos guitarras pretas no momento. 😕

Estas são as guitarras disponíveis agora, cada uma com a cor real:

- Fender Telecaster Player Series, na cor Butterscotch Blonde (amarelo-manteiga): R$ 5.400,00
- PRS SE Custom 24, na cor Eriza Verde: R$ 6.800,00
- Ibanez RG550 Genesis Collection, na cor Desert Sun Yellow (amarelo): R$ 7.500,00

Se alguma delas te interessar, posso passar as condições de pagamento e o frete. Posso ajudar em mais alguma coisa?

**Cliente:** Entendi. E o baixo Ibanez Bass 2X, ainda tem?

> tool `get_product_details` {"product_name": "Ibanez Bass 2X"}

**Assistente:** O Ibanez Bass 2X Electric Bass saiu do nosso catálogo e não é mais vendido, mesmo que ainda apareça alguma unidade no sistema.

Estes baixos estão disponíveis agora:

- Music Man Bass 4X Electric Bass: R$ 7.157,00
- Music Man Bass 1X Electric Bass: R$ 8.732,00
- Yamaha Bass 3X Electric Bass: R$ 11.445,00

Quer que eu veja as condições de pagamento ou mais detalhes de algum deles? Posso ajudar em mais alguma coisa?

