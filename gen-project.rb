require 'csv'
require 'fzf'
require 'pry'

input_file = 'input.csv'

db = []
CSV.foreach('db.csv', headers: true) do |row|
  db << row.to_h
end

data = []
CSV.foreach(input_file, headers: true) do |row|
  data << row.to_h.transform_keys(&:upcase)
end

keys_arr = data.first.keys
keys_filter = fzf(keys_arr, '-m')
data = data.map do |hash|
  hash.slice(*keys_filter)
end

# custom
data.reject! { |hash| hash["MODEL"].nil? }
data = data.map do |hash|
  make, model = hash["MODEL"].split(' ', 2)
  hash["MAKE"] = make
  hash["MODEL"] = model
  hash
end

data = data.group_by { |hash| hash["MODEL"] }
  .map { |model, items| items.first.merge("COUNT" => items.length) }

# end custom

binding.pry
