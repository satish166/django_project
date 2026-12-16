from itertools import combinations

from products_app.models import Order, Product


def get_transactions():
    """Return completed orders as a list of deduplicated product-name sets."""
    completed_orders = Order.objects.filter(
        status=Order.STATUS_COMPLETED
    ).prefetch_related('items__product')

    transactions = []
    for order in completed_orders:
        products = {item.product.name for item in order.items.all()}
        if products:
            transactions.append(products)
    return transactions


def calculate_support(itemset, transactions):
    """Return fraction of transactions containing every product in itemset."""
    total = len(transactions)
    if total == 0:
        return 0.0

    target = set(itemset)
    count = sum(1 for transaction in transactions if target.issubset(transaction))
    return count / total


def get_frequent_itemsets(transactions, min_support=0.06):
    """Generate frequent itemsets using level-wise Apriori pruning."""
    if not transactions:
        return {}

    tx_sets = [set(tx) for tx in transactions if tx]
    if not tx_sets:
        return {}

    all_products = sorted({name for tx in tx_sets for name in tx})
    frequent_itemsets = {}

    # Level 1: single products meeting min_support
    prev_level = set()
    for name in all_products:
        itemset = (name,)
        support = calculate_support(itemset, tx_sets)
        if support >= min_support:
            frequent_itemsets[itemset] = support
            prev_level.add(itemset)

    # Level k >= 2: prune candidates using downward-closure property
    size = 2
    while len(prev_level) >= size:
        candidates = set()
        frequent_items = sorted({item for s in prev_level for item in s})
        for candidate in combinations(frequent_items, size):
            if all(sub in prev_level for sub in combinations(candidate, size - 1)):
                candidates.add(candidate)

        if not candidates:
            break

        current_level = set()
        for candidate in sorted(candidates):
            support = calculate_support(candidate, tx_sets)
            if support >= min_support:
                frequent_itemsets[candidate] = support
                current_level.add(candidate)

        if not current_level:
            break

        prev_level = current_level
        size += 1

    return frequent_itemsets


def generate_rules(frequent_itemsets, min_confidence=0.25, min_lift=1.0):
    """Generate association rules meeting confidence and lift thresholds."""
    rules = []

    for itemset, support in frequent_itemsets.items():
        if len(itemset) < 2:
            continue

        for ant_size in range(1, len(itemset)):
            for antecedent in combinations(itemset, ant_size):
                consequent = tuple(item for item in itemset if item not in antecedent)
                antecedent_support = frequent_itemsets.get(antecedent, 0.0)
                consequent_support = frequent_itemsets.get(consequent, 0.0)
                if antecedent_support <= 0 or consequent_support <= 0:
                    continue

                confidence = support / antecedent_support
                lift = confidence / consequent_support

                if confidence >= min_confidence and lift > min_lift:
                    rules.append({
                        'antecedent': antecedent,
                        'consequent': consequent,
                        'support': support,
                        'confidence': confidence,
                        'lift': lift,
                    })

    return rules


def get_recommendations_for_products(product_names, rules, limit=4):
    """Return deduplicated top-ranked rule recommendations for a collection of products."""
    seed_set = {name for name in product_names if name}
    if not seed_set:
        return []

    best_by_product = {}

    for rule in rules:
        antecedent = set(rule['antecedent'])
        if antecedent and antecedent.issubset(seed_set):
            for recommended in rule['consequent']:
                if recommended in seed_set:
                    continue
                candidate = {
                    'product': recommended,
                    'confidence': rule['confidence'],
                    'lift': rule['lift'],
                    'support': rule['support'],
                }
                existing = best_by_product.get(recommended)
                if existing is None or (
                    candidate['lift'],
                    candidate['confidence'],
                    candidate['support'],
                ) > (
                    existing['lift'],
                    existing['confidence'],
                    existing['support'],
                ):
                    best_by_product[recommended] = candidate

    recommendations = sorted(
        best_by_product.values(),
        key=lambda x: (x['lift'], x['confidence'], x['support']),
        reverse=True,
    )
    return recommendations[:limit]


def get_recommendations(product_name, rules, limit=4):
    """Return deduplicated top-ranked rule recommendations for product_name."""
    return get_recommendations_for_products([product_name], rules, limit=limit)


def get_recommended_products_for_products(product_names, rules, limit=4):
    """Fetch available Product instances ordered by Apriori rule ranking for product_names."""
    recommendations = get_recommendations_for_products(product_names, rules, limit=limit)
    recommended_names = [item['product'] for item in recommendations]
    if not recommended_names:
        return []

    products_by_name = {
        product.name: product
        for product in Product.objects.filter(
            name__in=recommended_names,
            available=True,
        ).select_related('category')
    }
    return [products_by_name[name] for name in recommended_names if name in products_by_name]


def get_recommended_products(product_name, rules, limit=4):
    """Fetch available Product instances ordered by Apriori rule ranking."""
    return get_recommended_products_for_products([product_name], rules, limit=limit)
