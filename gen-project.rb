require 'csv'
require 'fzf'
require 'pry'

input_file = 'input.csv'

db = []
CSV.foreach('db.csv', headers: true) do |row|
  db << row.to_h.transform_keys(&:upcase)
end

data = []
CSV.foreach(input_file, headers: true) do |row|
  data << row.to_h
    .reject { |key,_| key.nil? }
    .transform_keys(&:upcase)
end

keys_arr = data.first.keys
keys_filter = fzf(keys_arr, '-m')
data = data.map do |hash|
  hash.slice(*keys_filter)
end

binding.pry
